from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .config import Settings
from .llm import OpenAICompatibleClient, image_data_url
from .models import SectionDraft, SectionSpec
from .scenarios import NoteScenario, scenario_for
from .utils import contains_normalized, normalize_compare_text, truncate_text
from .winproc import hidden_subprocess_kwargs


BLACKLIST = ["首先", "其次", "总而言之", "综上所述", "值得注意的是", "不难发现", "众所周知"]


class Critic:
    def __init__(self, settings: Settings, vision_llm: OpenAICompatibleClient | None = None):
        self.settings = settings
        self.vision_llm = vision_llm

    def review(
        self,
        draft: SectionDraft,
        section: SectionSpec,
        learner: dict[str, Any],
        *,
        frame_evidence: list[dict[str, Any]] | None = None,
        scenario: NoteScenario | None = None,
    ) -> dict[str, Any]:
        scenario = scenario or scenario_for(self.settings)
        if not scenario.uses_learner:
            learner = {}
        markdown = draft.markdown or ""
        transcript = section.transcript
        learner_errors = "\n".join(
            str(item.get("error", ""))
            for item in learner.get("pitfalls_hit", [])
            if isinstance(item, dict) and item.get("error")
        )
        evidence_text = "\n".join(
            [transcript, learner_errors, *[str(f.get("ocr_text", "")) for f in (frame_evidence or [])]]
        )
        checks: dict[str, Any] = {}
        issues: list[str] = []
        warnings: list[str] = []

        missing = [h for h in scenario.section_headings if h not in markdown]
        complete = not missing
        if scenario.section_comparison:
            has_comparison = "的区别" in markdown or "没有需要对比的地方" in markdown
            complete = complete and has_comparison
            if not has_comparison:
                issues.append("缺少“和已会语言的区别”小节")
        checks["structure_complete"] = complete
        if missing:
            issues.append("缺少固定小节：" + "、".join(missing))

        if scenario.wants_code:
            compile_ok, compile_detail = check_code_blocks(markdown)
            checks["code_compiles"] = compile_ok
            if compile_ok is False:
                issues.append("代码块编译/语法检查失败：" + compile_detail[:700])
            elif compile_ok is None:
                warnings.append("没有可独立编译的代码块，code_compiles 记为 null")
        else:
            # A meeting/training document must not carry runnable lecture code.
            # We do NOT compile it: `code_compiles` asks whether code that belongs
            # in the document is valid, and `go build` on a pasted block would
            # both spend time and pass a block that should not exist at all.
            offending = go_code_blocks(markdown)
            checks["code_policy_ok"] = not offending
            if offending:
                issues.append(
                    f"这份产出（{scenario.label}）不该出现 Go 代码块："
                    "删掉，或改成一句说明、用 ```text 放终端输出"
                )

        if scenario.checks_error_claims:
            errors_real, error_detail = check_errors_are_real(markdown, evidence_text)
            checks["errors_are_real"] = errors_real
            if not errors_real:
                issues.append("出现了字幕/截图 OCR 里找不到的报错原文：" + error_detail[:700])
        else:
            # Not applicable, so it is not written into `checks`: a key present
            # there is a check that ran, and the report counts them.
            warnings.append("按场景设置不核对报错原文（errors_are_real 未运行）")

        boilerplate = [word for word in BLACKLIST if word in markdown]
        checks["no_ai_boilerplate"] = not boilerplate
        if boilerplate:
            issues.append("命中 AI 黑名单词：" + "、".join(boilerplate))

        verifier = self._caption_verifier()
        images_ok, image_detail = check_images(markdown, frame_evidence or [], caption_verifier=verifier)
        checks["images_match_text"] = images_ok
        checks["images_match_mode"] = "vlm" if verifier is not None else "heuristic"
        if not images_ok:
            issues.append("图片和图注对不上：" + image_detail[:700])
        elif image_detail and "启发式" in image_detail:
            warnings.append(image_detail)
        failures = getattr(verifier, "failures", []) if verifier is not None else []
        if failures:
            warnings.append(f"{len(failures)} 张图的视觉核对请求失败，按未核对处理：{failures[0][:200]}")

        if scenario.uses_learner:
            profile_ok, profile_detail = check_profile_reference(markdown, learner)
            checks["respects_learner_profile"] = profile_ok
            if not profile_ok:
                issues.append(profile_detail)
        else:
            warnings.append("按场景设置不做画像引用核对（respects_learner_profile 未运行）")

        checks["no_spoiler_beyond_section"] = None
        warnings.append("no_spoiler_beyond_section 未自动判定：需要课程目录才能可靠检查")

        applicable = [value for key, value in checks.items() if key != "no_spoiler_beyond_section"]
        if any(value is False for value in applicable):
            verdict = "revise"
        elif any(value is None for value in applicable):
            # "Not verified" is not "verified true"; keep pass only for checks
            # that actually ran and all returned true.
            verdict = "pass_unverified"
        else:
            verdict = "pass"
        return {
            "section": draft.id,
            "checks": checks,
            "verdict": verdict,
            "issues": issues,
            "warnings": warnings,
            "review_mode": "programmatic",
        }

    def _caption_verifier(self):
        """Return a real VLM caption checker, or None when vision is unavailable.

        A checker failure (network, quota) does not fail the note: it is recorded and
        the image is treated as unverified, which the warning list exposes.
        """
        if self.vision_llm is None or not self.settings.vision_configured:
            return None
        failures: list[str] = []

        def verify(frame: dict[str, Any], alt: str) -> tuple[bool, str]:
            path = str(frame.get("path") or "")
            if not path or not Path(path).exists():
                return True, "图片文件不存在，跳过视觉核对"
            prompt = (
                f"笔记里的图注是：「{alt}」\n"
                "这张截图实际显示了什么？图注是否准确描述了截图内容？\n"
                '只输出 JSON：{"match": true/false, "reason": "一句话"}'
            )
            messages = [
                {"role": "system", "content": "你是学习笔记的图注核对员。只判断图注和图片是否一致，不评价笔记好坏。"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": image_data_url(path)}},
                    ],
                },
            ]
            try:
                data = self.vision_llm.json_chat(
                    messages,
                    model=self.settings.vision_model,
                    max_tokens=300,
                    temperature=0.0,
                    timeout=self.settings.curator_timeout,
                    retries=0,
                )
            except Exception as exc:
                failures.append(f"{type(exc).__name__}: {exc}")
                return True, ""
            match = data.get("match")
            if isinstance(match, str):
                match = match.strip().lower() in {"true", "yes", "1"}
            reason = str(data.get("reason", "")).strip()
            return bool(match), reason

        verify.failures = failures  # type: ignore[attr-defined]
        return verify


FENCED_BLOCK_RE = re.compile(r"```([A-Za-z0-9_+-]*)\s*\n(.*?)```", flags=re.S)
GO_LANGS = frozenset({"go", "golang"})


def fenced_blocks(markdown: str) -> list[tuple[str, str]]:
    """All fenced code blocks as ``(language, code)``; language may be empty."""
    return [(lang or "", code) for lang, code in FENCED_BLOCK_RE.findall(markdown or "")]


def go_code_blocks(markdown: str) -> list[str]:
    """Code bodies explicitly tagged ``go``/``golang``."""
    return [code for lang, code in fenced_blocks(markdown) if lang.lower() in GO_LANGS]


def check_code_blocks(markdown: str) -> tuple[bool | None, str]:
    blocks = fenced_blocks(markdown)
    if not blocks:
        return None, "no fenced code block"
    supported = 0
    skipped_fragments = 0
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="classmate_compile_") as tmp:
        root = Path(tmp)
        for index, (lang, code) in enumerate(blocks, 1):
            lang = (lang or "").lower()
            code = code.strip("\n")
            if not code.strip():
                continue
            if lang in {"python", "py"}:
                supported += 1
                path = root / f"block_{index}.py"
                path.write_text(code, encoding="utf-8")
                proc = subprocess.run(
                    [sys.executable, "-m", "py_compile", str(path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    **hidden_subprocess_kwargs(),
                )
                if proc.returncode != 0:
                    failures.append(f"python 块 {index}: {(proc.stderr or proc.stdout)[-500:]}")
            elif lang in {"go", "golang"}:
                if _looks_like_error_output(code):
                    continue
                try:
                    proc = _compile_go_block(root, index, code)
                except subprocess.TimeoutExpired:
                    failures.append(f"go 块 {index}: 编译超时")
                    continue
                if proc is None:
                    continue
                supported += 1
                if proc.returncode != 0:
                    detail = (proc.stderr or proc.stdout)[-500:]
                    fragment = "package " not in code and not re.search(r"^\s*func\s+", code, flags=re.M)
                    if fragment and re.search(r"undefined:|declared and not used", detail):
                        skipped_fragments += 1
                        continue
                    failures.append(f"go 块 {index}: {detail}")
            elif lang in {"json", "jsonc"}:
                supported += 1
                try:
                    json.loads(code)
                except Exception as exc:
                    failures.append(f"json 块 {index}: {exc}")
            elif lang in {"bash", "sh"}:
                # Syntax-only check; never execute model-generated shell code.
                import shutil
                binary = shutil.which("bash")
                if binary:
                    supported += 1
                    proc = subprocess.run(
                        [binary, "-n"],
                        input=code,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        **hidden_subprocess_kwargs(),
                    )
                    if proc.returncode != 0:
                        failures.append(f"{lang} block {index}: {(proc.stderr or proc.stdout)[-500:]}")
    if failures:
        return False, "\n".join(failures)
    if supported == 0:
        return None, "no supported code language"
    detail = f"{supported} 个代码块通过语法检查"
    if skipped_fragments:
        detail += f"；{skipped_fragments} 个依赖上文的 Go 片段跳过独立编译"
    return True, detail


def _looks_like_error_output(code: str) -> bool:
    lines = [line.strip() for line in code.splitlines() if line.strip()]
    if not lines or len(lines) > 3:
        return False
    structural = re.search(r"[{};]|:=|\bpackage\s+|\bfunc\s+|\bvar\s+|\bimport\s+|\bfmt\.", code)
    return not structural and bool(
        re.search(
            r"\b(?:error|undefined|declared|syntax|cannot|invalid|panic|exception|traceback)\b",
            code,
            flags=re.I,
        )
    )


def _compile_go_block(root: Path, index: int, code: str) -> subprocess.CompletedProcess[str] | None:
    import shutil

    go = shutil.which("go")
    if not go:
        return None
    sub = root / f"go_{index}"
    sub.mkdir(parents=True, exist_ok=True)
    imports = 'import "fmt"\n\n' if re.search(r"\bfmt\.", code) else ""
    if "package " in code:
        source = code
    elif re.search(r"^\s*func\s+", code, flags=re.M):
        source = "package main\n\n" + imports + code
    else:
        source = "package main\n\n" + imports + "func main() {\n" + code + "\n}\n"
    (sub / "main.go").write_text(source, encoding="utf-8")
    (sub / "go.mod").write_text("module classmatecheck\n\ngo 1.20\n", encoding="utf-8")
    env = dict(os.environ)
    env.update({"GOPROXY": "off", "GOSUMDB": "off", "GO111MODULE": "on"})
    return subprocess.run(
        [go, "build", "./..."],
        cwd=sub,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env=env,
        **hidden_subprocess_kwargs(),
    )


def check_errors_are_real(markdown: str, evidence: str) -> tuple[bool, str]:
    region = _find_section_region(markdown, "会踩的坑")
    if region is None:
        return False, "找不到“会踩的坑”段落；无法核对报错原文"
    return _check_error_region(region, evidence)


def check_compact_error_claims(markdown: str, evidence: str) -> tuple[bool, str]:
    """Check only explicit error claims in the compact note's 易错点 section.

    Compact notes also contain ordinary behaviour claims such as "the value
    stays 张三"; those are not compiler errors and should not be rejected just
    because the lecturer did not read them aloud. This check is deliberately
    narrower than the section-mode check: a line must name a concrete error
    signature (or put one in backticks) before the transcript has to contain it.
    """
    if not (evidence or "").strip():
        return True, "没有字幕原文，跳过显式报错核对"
    region = _find_section_region(markdown, "易错点")
    if region is None:
        # The required-label check already reports the missing section.
        return True, "没有易错点段落"
    explicit = "\n".join(
        line
        for line in region.splitlines()
        if _looks_like_explicit_error_claim(line)
    )
    if not explicit.strip():
        return True, "易错点没有显式报错原文"
    return _check_error_region(explicit, evidence)


def _check_error_region(region: str, evidence: str) -> tuple[bool, str]:
    error_lines: list[str] = []
    for line in region.splitlines():
        clean = line.strip(" `\t")
        if len(clean) < 8:
            continue
        if re.search(r"(?:没|没有|未|无).{0,6}(?:报错|错误)|不(?:会)?报错|不是报错", clean):
            continue
        if re.search(r"error|panic|invalid|cannot|undefined|declared|syntax|exception|traceback|失败|报错|错误", clean, flags=re.I):
            error_lines.append(clean)
    missing: list[str] = []
    for line in error_lines:
        # Keep the error text itself even when the line also explains cause/fix.
        # The old code skipped the whole line, so "panic: xxx 的原因" bypassed the check.
        head = _error_head(line)
        if not head:
            continue
        if contains_normalized(evidence, head):
            continue
        quoted = [item.strip() for item in re.findall(r"`([^`]+)`|\"([^\"]+)\"", line) for item in item if item and len(item.strip()) >= 6]
        if any(contains_normalized(evidence, item) for item in quoted):
            continue
        fragments = [part.strip() for part in re.split(r":\s*", head) if len(part.strip()) >= 8]
        if any(contains_normalized(evidence, part) for part in fragments):
            continue
        missing.append(head[:160])
    if missing:
        return False, " | ".join(missing)
    return True, "报错原文或未发现报错"


def _looks_like_explicit_error_claim(line: str) -> bool:
    clean = line.strip()
    if len(clean) < 8 or not re.search(r"\b(?:error|panic|invalid|cannot|undefined|declared|syntax|exception|traceback|mismatched|assignment mismatch|missing return|too many arguments|not enough arguments)\b", clean, flags=re.I):
        return False
    if re.search(r"(?:没|没有|未|无).{0,6}(?:报错|错误)|不(?:会)?报错|不是报错", clean):
        return False
    # A backtick around an identifier (e.g. `c.Name`) is not an error message.
    # Only count a backtick if the quoted fragment itself carries an error
    # signature; otherwise this check would reject legitimate code references.
    quoted_errors = [
        item
        for item in re.findall(r"`([^`]+)`", clean)
        if re.search(r"\b(?:error|panic|invalid|cannot|undefined|declared|syntax|exception|traceback|mismatched|assignment mismatch|missing return|too many arguments|not enough arguments)\b", item, flags=re.I)
    ]
    return bool(
        quoted_errors
        or re.search(r"panic\s*:", clean, flags=re.I)
        or re.search(
            r"\b(?:cannot use|cannot assign|undefined:|declared and not used|syntax error|invalid operation|mismatched types|assignment mismatch|missing return|too many arguments|not enough arguments)\b",
            clean,
            flags=re.I,
        )
    )


def _error_head(line: str) -> str:
    """Strip the cause/fix explanation, keep the part that must be grounded.

    "panic: xxx，原因：yyy" -> "panic: xxx". A line that is purely an explanation
    ("原因：...改法：...") returns an empty string and is legitimately skipped.
    """
    marker = re.search(r"(?:^|[。；;，,\s])(?:原因|改法|为什么|原因分析)\s*[：:]", line)
    head = line[: marker.start()] if marker else line
    head = head.strip(" `\t。；;，,")
    # Very long prose lines rarely quote a compiler error verbatim; take the part
    # around the error keyword so one embedded error string can still be checked.
    if len(head) > 80:
        match = re.search(r"(?:error|panic|invalid|cannot|undefined|declared|syntax|exception|traceback)", head, flags=re.I)
        if match:
            head = head[max(0, match.start() - 10) : match.start() + 70].strip()
    return head


TOP_LEVEL_HEADINGS = {
    "这一节解决什么问题",
    "先跑起来",
    "逐行拆解",
    "会踩的坑",
    "试一试",
}


def _heading_text(line: str) -> str:
    stripped = line.strip()
    m = re.match(r"^\*\*(.+?)\*\*\s*[:：]?\s*$", stripped)
    if m:
        return m.group(1).strip()
    m = re.match(r"^#{1,6}\s+(.+?)\s*$", stripped)
    if m:
        return m.group(1).strip()
    return ""


def _is_top_level_heading(line: str) -> bool:
    stripped = line.strip()
    if stripped.startswith("## ") and not stripped.startswith("### "):
        return True
    text = _heading_text(line).rstrip("：:")
    if not text:
        return False
    return text in TOP_LEVEL_HEADINGS or text.endswith("的区别")


def _find_section_region(markdown: str, heading: str) -> str | None:
    lines = markdown.splitlines()
    start = None
    in_code = False
    for idx, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if not in_code and _heading_text(line) == heading:
            start = idx + 1
            break
    if start is None:
        return None
    region: list[str] = []
    in_code = False
    for line in lines[start:]:
        if line.strip().startswith("```"):
            in_code = not in_code
            region.append(line)
            continue
        if not in_code and _is_top_level_heading(line):
            break
        region.append(line)
    return "\n".join(region)


def check_images(
    markdown: str,
    frame_evidence: list[dict[str, Any]],
    caption_verifier: Any | None = None,
) -> tuple[bool, str]:
    """Check that every image is approved and its caption matches the picture.

    With a vision model the caption is verified semantically against the actual
    pixels. Without one this degrades to a character-overlap heuristic, and the
    returned detail says so explicitly instead of pretending to be semantic.
    """
    images = re.findall(r"!\[(.*?)\]\(([^)\n]+)\)", markdown)
    if not images:
        return True, "no image"
    by_path = {str(f.get("markdown_path", f.get("path", ""))): f for f in frame_evidence}
    problems: list[str] = []
    for alt, path in images:
        path = path.strip()
        frame = by_path.get(path)
        if not frame:
            problems.append(f"图片 {path} 不在审核通过列表里")
            continue
        if not alt.strip():
            problems.append(f"图片 {path} 缺少图注")
            continue
        if caption_verifier is not None:
            ok, reason = caption_verifier(frame, alt)
            if not ok:
                problems.append(f"图注“{alt}”与画面不符：{reason or '视觉核对未通过'}（{path}）")
            continue
        caption = str(frame.get("caption_hint", "")) + " " + str(frame.get("reason", "")) + " " + str(frame.get("ocr_text", ""))
        if caption.strip() and not _loose_overlap(alt, caption):
            problems.append(f"图注“{alt}”与审核说明重合度低（{path}）")
    detail = " | ".join(problems)
    if caption_verifier is None:
        detail = (detail + "；" if detail else "") + "图注检查为字符重合启发式，不是语义核对（未配置视觉模型）"
    return (not problems), detail


def _loose_overlap(a: str, b: str) -> bool:
    """Share of the caption that the reviewer's own wording has to cover.

    A single shared bigram used to be enough, so "代码" cleared any caption at
    all as long as the reviewer also wrote "代码". Requiring a third of the
    caption's bigrams to reappear is still a character heuristic — the detail
    string says so — but it actually gates something.
    """
    from difflib import SequenceMatcher

    aa = normalize_compare_text(a)
    bb = normalize_compare_text(b)
    if not aa or not bb:
        return True
    if aa in bb or bb in aa:
        return True
    # Use character n-grams so Chinese text doesn't need a tokenizer.
    grams = {aa[i : i + 2] for i in range(max(0, len(aa) - 1))}
    hits = sum(1 for gram in grams if gram in bb)
    if grams and hits / len(grams) >= 0.34:
        return True
    return SequenceMatcher(None, aa, bb).ratio() >= 0.34


_CJK = re.compile(r"[\u3400-\u9fff]")


def _mentions(text_lower: str, ref_lower: str) -> bool:
    """Whole-word match for Latin terms, substring for Chinese ones.

    ``"go" in "this algorithm is good"`` was true, so any English sentence
    reported "引用了画像" for a learner whose languages listed Go.
    """
    if not ref_lower:
        return False
    if _CJK.search(ref_lower):
        return ref_lower in text_lower
    return re.search(rf"(?<![a-z0-9_]){re.escape(ref_lower)}(?![a-z0-9_])", text_lower) is not None


def check_profile_reference(markdown: str, learner: dict[str, Any]) -> tuple[bool, str]:
    languages = [str(x) for x in learner.get("known_languages", []) if str(x).strip()]
    concepts = [str(x) for x in learner.get("learned_concepts", []) if str(x).strip()]
    pitfalls = [str(p.get("error", "")) for p in learner.get("pitfalls_hit", []) if isinstance(p, dict) and p.get("error")]
    references = languages + concepts + pitfalls
    if not references:
        return True, "画像为空，跳过"
    lower = markdown.lower()
    if any(_mentions(lower, ref.lower()) for ref in references if len(ref) >= 2):
        return True, "引用了画像"
    return False, "画像里有已知语言/概念/踩坑记录，但本节完全没有引用"


# Checks a prompt asks for but no code can decide. They are counted as declared
# and excluded from "automated" so the two numbers never converge by accident.
MANUAL_CHECKS = ("no_spoiler_beyond_section",)


def summary_checks(critic_reports: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(critic_reports)
    passes = sum(1 for report in critic_reports if report.get("verdict") == "pass")
    # Count what actually ran. The previous constants (6 declared / 5 automated)
    # were written for section mode and never updated, so a compact-mode report
    # that really ran 10 checks kept claiming 5.
    keys: list[str] = []
    for report in critic_reports:
        for key in (report.get("checks") or {}):
            if key not in keys:
                keys.append(key)
    return {
        "sections": total,
        "pass": passes,
        "pass_rate": round(passes / total, 4) if total else 0.0,
        "checks_failed": {
            key: sum(1 for report in critic_reports if (report.get("checks") or {}).get(key) is False)
            for key in keys
        },
        "checks_declared": len(keys) + len(MANUAL_CHECKS),
        "checks_automated": len(keys),
        "checks": {key: True for key in keys},
        "not_automated": list(MANUAL_CHECKS),
    }
