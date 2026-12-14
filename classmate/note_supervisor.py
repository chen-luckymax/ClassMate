from __future__ import annotations

import re
from typing import Any

from .critic import (
    BLACKLIST,
    check_code_blocks,
    check_compact_error_claims,
    check_images,
    check_profile_reference,
)
from .models import SectionDraft, SectionSpec
from .scenarios import COURSE, NoteScenario, scenario_for
from .teacher import Teacher
from .utils import normalize_compare_text


def validate_compact_note(
    markdown: str,
    approved_frames: list[dict[str, Any]],
    learner: dict[str, Any],
    transcript: str = "",
    scenario: NoteScenario | None = None,
) -> dict[str, Any]:
    scenario = scenario or COURSE
    text = markdown or ""
    issues: list[str] = []
    warnings: list[str] = []
    h1 = re.findall(r"^#\s+(.+?)\s*$", text, flags=re.M)
    h2 = re.findall(r"^##\s+(.+?)\s*$", text, flags=re.M)
    if len(h1) != 1:
        issues.append("只能有一个一级标题")
    # Sections are the whole point: one per item, then the closing parts.
    enough_sections = len(h2) >= scenario.min_sections
    if not enough_sections:
        issues.append(
            f"只有 {len(h2)} 个二级小节，至少要有 {scenario.min_sections} 个：{scenario.section_hint}"
        )

    missing = [label for label in scenario.required_labels if label not in text]
    labels_ok = not missing
    if missing:
        issues.append("缺少必须有的部分：" + "、".join(missing))

    bold = re.findall(r"^\*\*([^*\n]{2,24})\*\*\s*$", text, flags=re.M)
    if h2:
        plain_sections = True
    else:
        # Legacy layout with bold labels still passes, so old notes don't suddenly fail.
        plain_sections = len(bold) >= scenario.min_sections
        if not plain_sections:
            issues.append(f"既没有二级小节，也没有 {scenario.min_sections} 个加粗小节，读者拿不走东西")

    code_blocks = re.findall(r"```([A-Za-z0-9_+-]*)\s*\n(.*?)```", text, flags=re.S)
    go_blocks = [code for lang, code in code_blocks if (lang or "").lower() in {"go", "golang"}]
    compile_ok, compile_detail = check_code_blocks(text)
    code_chars = sum(len(re.sub(r"\s+", "", code)) for code in go_blocks)
    code_lines = sum(len([line for line in code.splitlines() if line.strip()]) for code in go_blocks)
    # Three limits, two of them whole-document: one short block per technique is
    # the requested shape, a single 40-line block is what made a note
    # unreadable, and a note that pastes half a program is not a note either.
    longest = max(
        (len([line for line in code.splitlines() if line.strip()]) for code in go_blocks),
        default=0,
    )
    code_compact = (
        code_chars <= scenario.max_code_chars
        and code_lines <= scenario.max_code_lines
        and longest <= scenario.max_block_lines
    )
    if scenario.wants_code:
        # Only judge code when the lecture actually showed code. Demanding a Go block
        # from a lecture about algorithms was the reason every non-code lesson failed.
        code_ok = (bool(go_blocks) and compile_ok is not False) or not go_blocks
        if go_blocks and compile_ok is False:
            issues.append("代码块检查失败：" + compile_detail[:500])
        if not code_compact:
            issues.append(
                f"代码太长（最长一块 {longest} 行，全部 {code_lines} 行 / {code_chars} 字符）。"
                f"每种写法单独一个块，每块不超过 {scenario.max_block_lines} 行"
            )
    else:
        # `wants_code=False` used to be a comment in the scenario file that nothing
        # read: a meeting whose model pasted a Go block was still run and rendered.
        code_ok = not go_blocks
        if go_blocks:
            issues.append(f"这份产出（{scenario.label}）不该出现代码块：删掉，或改成一句说明")
    # The note kept using Info() in 易错点 even when no section defined it, which
    # leaves the reader hunting for a method that does not exist. Only a code
    # course can be graded on this at all.
    if scenario.checks_code_identifiers and re.search(r"\bInfo\s*\(", text) and not re.search(
        r"func\s*(?:\([^)]*\)\s*)?Info\s*\(", "".join(go_blocks)
    ):
        issues.append("易错点引用了一个正文里没有定义的方法；换成正文里真正出现过的名字")

    images = re.findall(r"!\[(.*?)\]\(([^)\n]+)\)", text)
    images_ok, image_detail = check_images(text, approved_frames)
    if not images_ok:
        issues.append("图片不合格：" + image_detail[:400])
    if approved_frames and not images:
        images_ok = False
        issues.append("有审核通过的截图，但笔记一张都没用")

    compact_chars = len(re.sub(r"\s+", "", text))
    length_ok = scenario.min_chars <= compact_chars <= scenario.max_chars
    if compact_chars < scenario.min_chars:
        issues.append(f"内容太短（{compact_chars} 字），至少把怎么写/怎么用讲清楚")
    elif compact_chars > scenario.max_chars:
        issues.append(f"内容太长（{compact_chars} 字），删掉重复解释和课堂流水账")

    boilerplate = [word for word in BLACKLIST if word in text]
    boilerplate_ok = not boilerplate
    if boilerplate:
        issues.append("出现 AI 套话：" + "、".join(boilerplate))

    # A compact note is allowed to explain a concept, but an explicit compiler
    # error or panic must have appeared in the lecture transcript. Without this
    # gate `quality_status=pass` only proved that the Markdown looked right.
    # Meetings quote server errors that were never spoken aloud, so the gate is
    # course-only; the "no 易错 section" warning is course-only for the same reason.
    error_grounded = True
    if scenario.checks_error_claims:
        error_grounded, error_detail = check_compact_error_claims(text, transcript)
        if not error_grounded:
            issues.append("易错点里的报错原文在字幕中找不到证据：" + error_detail[:300])
        if transcript.strip() and not re.search(r"易错", text):
            warnings.append("没有易错点段落，未做报错核对。")

    profile_ok = True
    if scenario.uses_learner:
        profile_ok, profile_detail = check_profile_reference(text, learner)
        if not profile_ok:
            warnings.append(profile_detail)

    checks: dict[str, bool] = {
        "single_title": len(h1) == 1,
        "required_labels": labels_ok,
        "enough_sections": enough_sections,
        "images_match_text": images_ok,
        "length_ok": length_ok,
        "no_ai_boilerplate": boilerplate_ok,
    }
    # A check only enters the report when this scenario is actually graded on it.
    # `go_example`/`code_compact` used to be present for meetings too, where they
    # were always true and inflated "checks automated" by two.
    if scenario.wants_code:
        checks["go_example"] = code_ok
        checks["code_compact"] = code_compact
    # Only declare the checks this scenario is actually graded on, so
    # report.json cannot claim a meeting note failed on a lecture rule.
    if scenario.checks_error_claims:
        checks["error_claims_grounded"] = error_grounded
    if scenario.uses_learner:
        checks["respects_learner_profile"] = profile_ok
    passed_count = sum(1 for value in checks.values() if value)
    score = round(passed_count / len(checks), 4)
    return {
        "verdict": "pass" if not issues else "revise",
        "checks": checks,
        "issues": issues,
        "warnings": warnings,
        "review_mode": "compact_supervisor",
        "compact_chars": compact_chars,
        "score": score,
    }


def ensure_compact_images(markdown: str, approved_frames: list[dict[str, Any]]) -> str:
    """Deterministic fallback: if the model forgot images, insert one approved frame."""
    if not approved_frames or re.search(r"!\[.*?\]\([^)\n]+\)", markdown):
        return markdown
    candidates = sorted(
        approved_frames,
        key=lambda f: (
            1 if str(f.get("content_type", "")) in {"code", "diagram", "table"} else 0,
            float(f.get("ocr_confidence", 0.0) or 0.0),
        ),
        reverse=True,
    )
    frame = candidates[0]
    path = str(frame.get("markdown_path") or frame.get("path") or "")
    if not path:
        return markdown
    caption = re.sub(r"\s+", " ", str(frame.get("caption_hint") or "课堂截图")).strip()[:100]
    block = f"![{caption}]({path})\n> 图：{caption}"
    label = "**口诀**"
    if label in markdown:
        return markdown.replace(label, block + "\n\n" + label, 1)
    return markdown.rstrip() + "\n\n" + block + "\n"


class NoteSupervisor:
    """Bounded self-iteration: generate, validate, repair once, validate again."""

    def __init__(self, settings: Any, teacher: Teacher):
        self.settings = settings
        self.teacher = teacher

    def generate(
        self,
        *,
        video_title: str,
        duration: float,
        sections: list[SectionSpec],
        approved_frames: list[dict[str, Any]],
        learner: dict[str, Any],
        progress: Any = None,
        style_context: str = "",
        scenario: NoteScenario | None = None,
    ) -> tuple[SectionDraft, dict[str, Any]]:
        scenario = scenario or scenario_for(self.settings)
        if not scenario.uses_learner:
            # A meeting has no learner: the archive's "explain with a runnable
            # example" rules would leak into minutes that nobody asked to teach.
            style_context = ""
        draft = self.teacher.generate_compact(
            video_title=video_title,
            duration=duration,
            sections=sections,
            approved_frames=approved_frames,
            learner=learner,
            style_context=style_context,
            scenario=scenario,
        )
        transcript = "\n".join(
            str(getattr(section, "transcript", "") or "") for section in sections
        ).strip()
        draft.markdown = ensure_compact_images(draft.markdown, approved_frames)
        report = validate_compact_note(
            draft.markdown, approved_frames, learner, transcript=transcript, scenario=scenario
        )
        initial_score = float(report.get("score", 0.0))
        best_draft = draft
        best_report = report
        repairs = 0
        max_repairs = max(0, int(getattr(self.settings, "compact_note_max_repairs", 1)))
        while report.get("verdict") != "pass" and repairs < max_repairs:
            repairs += 1
            if progress:
                progress(f"自我迭代：修第 {repairs} 轮", 0.72 + 0.08 * repairs)
            try:
                revised = self.teacher.generate_compact(
                    video_title=video_title,
                    duration=duration,
                    sections=sections,
                    approved_frames=approved_frames,
                    learner=learner,
                    # The repair round used to drop this, so the one regeneration
                    # that exists to fix problems quietly ignored the learner's
                    # standing rules. The per-section path always passed it.
                    style_context=style_context,
                    previous_note=draft.markdown,
                    revision_notes=list(report.get("issues", [])),
                    scenario=scenario,
                )
            except Exception as exc:
                best_report = dict(best_report)
                best_report["issues"] = list(best_report.get("issues", [])) + [
                    f"第 {repairs} 轮修订失败：{type(exc).__name__}: {exc}"
                ]
                break
            revised.markdown = ensure_compact_images(revised.markdown, approved_frames)
            revised_report = validate_compact_note(
                revised.markdown,
                approved_frames,
                learner,
                transcript=transcript,
                scenario=scenario,
            )
            revised.revisions = repairs
            if float(revised_report.get("score", 0.0)) >= float(best_report.get("score", 0.0)):
                best_draft = revised
                best_report = revised_report
            draft = revised
            report = revised_report
        best_report = dict(best_report)
        best_report["initial_score"] = initial_score
        best_report["final_score"] = float(best_report.get("score", 0.0))
        best_report["repairs"] = repairs
        if best_report.get("verdict") != "pass":
            best_report["warnings"] = list(best_report.get("warnings", [])) + [
                "自我迭代已达到上限，保留当前最佳版本并标记 needs_review。"
            ]
        best_draft.critic = best_report
        return best_draft, best_report
