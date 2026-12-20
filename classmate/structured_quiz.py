"""Grounded non-code quiz questions extracted from a course note.

Only facts already written in the note are turned into cloze questions: a
sentence with one unambiguous inline-code term becomes the stem, other code
terms from the same note become distractors, and the original sentence is kept
as the explanation. When the note lacks enough candidates the question is
marked ``uncertain`` and grading refuses to guess.
"""

from __future__ import annotations

import hashlib
import random
import re
from dataclasses import dataclass
from typing import Any

from .learner.concepts import clean_concept_name

_CODE_TOKEN = re.compile(r"`([^`\n]{1,28})`")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_TIMESTAMP = re.compile(r"\b(\d{1,2}:\d{2}(?::\d{2})?)\b")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_FENCE = re.compile(r"^\s*(```|~~~)")
_STRIP_MD = re.compile(r"[*_>]+")
_CLUE_PREFIXES = ("为什么这样", "改了会怎样", "什么时候用", "怎么写", "会踩的坑", "易错", "注意", "记住")
_SKIP_PREFIXES = ("运行结果", "改后运行结果", "改后输出", "输出", "图", "练习", "试一试", "改这里")
_EXERCISE_TITLES = ("练习", "试一试", "上手练习", "动手练习", "课后练习", "综合练习")
_HEADING_TS_RE = re.compile(r"\s*\[?\b\d{1,2}:\d{2}(?::\d{2})?\]?\s*$")
_HEADING_NUM_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*[、.．]\s*|第\s*\d+\s*[节章集讲]\s*)")


@dataclass(frozen=True)
class StructuredQuestion:
    key: str
    kind: str
    title: str
    prompt: str
    options: tuple[str, ...]
    answer_index: int | None
    answer_text: str
    explanation: str
    source_anchor: str
    certainty: str = "confirmed"
    reason: str = ""

    @property
    def label(self) -> str:
        return f"{self.title}｜{self.source_anchor}"[:90]

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "kind": self.kind,
            "title": self.title,
            "prompt": self.prompt,
            "options": list(self.options),
            "answer_index": self.answer_index,
            "answer_text": self.answer_text,
            "explanation": self.explanation,
            "source_anchor": self.source_anchor,
            "certainty": self.certainty,
            "reason": self.reason,
        }


def _clean_text(raw: str) -> str:
    text = _IMAGE.sub("", raw)
    text = _STRIP_MD.sub("", text).strip()
    return re.sub(r"\s+", " ", text)


def _valid_token(token: str) -> bool:
    token = (token or "").strip()
    if not (2 <= len(token) <= 24) or any(ch.isspace() for ch in token):
        return False
    if re.search(r"[A-Za-z0-9]", token):
        return True
    # Non-code subjects quote key terms like `边际成本` or `贡献毛益` in
    # backticks too; accept a short pure-Chinese term, not stray punctuation.
    return bool(re.search(r"[\u4e00-\u9fff]{2,}", token))


def _concept_from_heading(heading: str) -> str:
    """Use the section topic as the quiz concept, never '小测'/'改了会怎样'."""
    text = _HEADING_TS_RE.sub("", str(heading or "").strip())
    text = _HEADING_NUM_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" -·|：:")
    return clean_concept_name(text, limit=24)


def _source_anchor(heading: str, heading_ts: str, line: str, paragraph: int) -> str:
    anchor = heading or "笔记正文"
    if heading_ts:
        anchor = f"{anchor} · {heading_ts}"
    else:
        match = _TIMESTAMP.search(line)
        if match:
            anchor = f"{anchor} · {match.group(1)}"
    return f"{anchor} · 第 {paragraph} 段"


def _collect_note(markdown: str) -> tuple[list[tuple[str, str, int, str, str]], list[str]]:
    """Return candidate sentences and all unique inline-code tokens."""
    sentences: list[tuple[str, str, int, str, str]] = []
    tokens: list[str] = []
    heading, heading_ts = "", ""
    in_fence = False
    fence_mark = ""
    skip_section = False
    paragraph = 0
    for raw_line in (markdown or "").splitlines():
        fence = _FENCE.match(raw_line)
        if fence:
            mark = fence.group(1)
            if not in_fence:
                in_fence, fence_mark = True, mark
            elif mark == fence_mark:
                in_fence, fence_mark = False, ""
            continue
        if in_fence:
            continue
        line = raw_line.strip()
        if not line:
            continue
        head = _HEADING.match(line)
        if head:
            heading = _clean_text(head.group(2))
            match = _TIMESTAMP.search(heading)
            heading_ts = match.group(1) if match else ""
            paragraph = 0
            skip_section = any(word in heading for word in _EXERCISE_TITLES)
            continue
        if skip_section:
            continue
        text = _clean_text(line)
        if not text or text.startswith(_SKIP_PREFIXES) or _IMAGE.search(line):
            continue
        paragraph += 1
        found = [m.strip() for m in _CODE_TOKEN.findall(line) if _valid_token(m)]
        for token in found:
            if token not in tokens:
                tokens.append(token)
        if found:
            sentences.append((text, heading, paragraph, heading_ts, line))
    return sentences, tokens


def _question_from_sentence(
    sentence: tuple[str, str, int, str, str],
    tokens: list[str],
    index: int,
) -> StructuredQuestion | None:
    text, heading, paragraph, heading_ts, raw_line = sentence
    found = [m.strip() for m in _CODE_TOKEN.findall(raw_line) if _valid_token(m)]
    unique = list(dict.fromkeys(found))
    if len(unique) != 1 or found.count(unique[0]) != 1:
        return None
    if "这一行" in text or "改这里" in text:
        return None
    answer = unique[0]
    if not (2 <= len(answer) <= 24):
        return None
    clue = any(prefix in text for prefix in _CLUE_PREFIXES)
    if len(text) < 16 or len(text) > 190:
        return None
    # Prefer explicit explanatory clue lines; plain body lines are still usable.
    if not clue and not heading:
        return None
    prompt_text = text.replace(f"`{answer}`", "____", 1)
    key = hashlib.sha1(f"{text}|{answer}".encode("utf-8")).hexdigest()[:12]
    others = [tok for tok in tokens if tok != answer]
    rng = random.Random(key)
    rng.shuffle(others)
    distractors = others[:3]
    explanation = text
    anchor = _source_anchor(heading, heading_ts, text, paragraph)
    title = _concept_from_heading(heading)
    label_match = re.match(r"^([^：:]{2,8})[：:]", text)
    if not title and label_match:
        title = clean_concept_name(label_match.group(1).strip(), limit=24)
    if not title:
        title = clean_concept_name(answer, limit=24)
    if not title:
        title = "笔记要点"
    if len(distractors) < 3:
        options = (answer, *distractors)
        return StructuredQuestion(
            key=key,
            kind="cloze",
            title=title,
            prompt=prompt_text,
            options=tuple(options),
            answer_index=None,
            answer_text=answer,
            explanation=explanation,
            source_anchor=anchor,
            certainty="uncertain",
            reason="同一篇笔记里的候选词不足 3 个，凑不齐 4 个选项，小页不瞎判。",
        )
    option_list = [answer, *distractors]
    rng.shuffle(option_list)
    return StructuredQuestion(
        key=key,
        kind="cloze",
        title=title,
        prompt=prompt_text,
        options=tuple(option_list),
        answer_index=option_list.index(answer),
        answer_text=answer,
        explanation=explanation,
        source_anchor=anchor,
        certainty="confirmed",
    )


def build_note_questions(markdown: str, *, limit: int = 5) -> list[StructuredQuestion]:
    """Structured questions grounded in one note, clue sentences first."""
    sentences, tokens = _collect_note(markdown)
    scored: list[tuple[int, int, StructuredQuestion]] = []
    seen: set[str] = set()
    for idx, sentence in enumerate(sentences):
        question = _question_from_sentence(sentence, tokens, idx)
        if question is None or question.key in seen:
            continue
        seen.add(question.key)
        clue_rank = 0 if any(p in question.explanation for p in ("改了会怎样", "为什么这样", "会踩的坑", "易错")) else 1
        scored.append((clue_rank, idx, question))
    scored.sort(key=lambda row: (row[0], row[1]))
    return [row[2] for row in scored[: max(0, int(limit))]]


def grade_structured(question: StructuredQuestion | dict[str, Any], selected_index: int | None) -> dict[str, Any]:
    """Grade one choice without guessing when the question is uncertain."""
    if isinstance(question, dict):
        data = question
    else:
        data = question.to_dict()
    certainty = str(data.get("certainty") or "uncertain")
    answer_index = data.get("answer_index")
    answer_text = str(data.get("answer_text") or "")
    explanation = str(data.get("explanation") or "")
    anchor = str(data.get("source_anchor") or "")
    options = list(data.get("options") or [])
    if certainty != "confirmed" or not isinstance(answer_index, int) or not (0 <= answer_index < len(options)):
        return {
            "ok": True,
            "verdict": "uncertain",
            "correct": None,
            "title": "这题小页没法确认",
            "answer_index": None,
            "answer_text": answer_text,
            "explanation": str(data.get("reason") or "笔记里信息不足，小页不瞎判。"),
            "source_anchor": anchor,
        }
    if selected_index is None or not isinstance(selected_index, int) or not (0 <= selected_index < len(options)):
        return {
            "ok": True,
            "verdict": "uncertain",
            "correct": None,
            "title": "还没选答案",
            "answer_index": None,
            "answer_text": answer_text,
            "explanation": "先选一个选项，再点「提交答案」。",
            "source_anchor": anchor,
        }
    correct = selected_index == answer_index
    return {
        "ok": True,
        "verdict": "correct" if correct else "incorrect",
        "correct": correct,
        "title": "答对啦！" if correct else "差一点，再看看解析",
        "answer_index": answer_index,
        "answer_text": answer_text,
        "explanation": explanation,
        "source_anchor": anchor,
    }


def quiz_result_html(question: StructuredQuestion | dict[str, Any], result: dict[str, Any]) -> str:
    import html as _html

    data = question.to_dict() if isinstance(question, StructuredQuestion) else dict(question)
    verdict = str(result.get("verdict") or "uncertain")
    color = {"correct": "#256E68", "incorrect": "#B3382C", "uncertain": "#8A6A2F"}.get(verdict, "#3B2E26")
    raw_title = _html.escape(str(result.get("title") or ""))
    title = raw_title if verdict != "incorrect" or raw_title.startswith("✗") else f"✗ 答错了：{raw_title}"
    lines = [
        f'<p style="margin:0 0 6px 0;color:{color};font-weight:700;">{title}</p>'
    ]
    if verdict in {"correct", "incorrect"} and result.get("answer_index") is not None:
        idx = int(result["answer_index"])
        letter = chr(ord("A") + idx) if 0 <= idx < 26 else "?"
        answer = _html.escape(str(data.get("answer_text") or result.get("answer_text") or ""))
        if len(answer) > 40:
            answer = answer[:40].rstrip() + "…"
        lines.append(f'<p style="margin:0 0 4px 0;"><b>正确答案：</b>{letter}. {answer}</p>')
    explanation = _html.escape(str(result.get("explanation") or ""))
    if explanation:
        lines.append(f'<p style="margin:0 0 4px 0;color:#4A3B30;">解析：{explanation}</p>')
    anchor = _html.escape(str(result.get("source_anchor") or ""))
    if anchor:
        lines.append(f'<p style="margin:2px 0 0 0;color:#8D7D6E;font-size:11px;">来源：{anchor}</p>')
    return "".join(lines)