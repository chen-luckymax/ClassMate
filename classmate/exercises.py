"""Extract answerable coding exercises from a generated note.

The note is rendered as one HTML document by the UI, so a Streamlit button cannot
be inserted under each fenced block in place. Instead this module finds the
exercise sections (per-section "试一试" and the closing "练习"), splits out their
runnable Go starter code, and keeps the surrounding statement as the question.

It is deliberately pure: no filesystem, LLM or Streamlit, so the parsing rules are
unit-testable and the API/UI/CLI can share one extraction.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>.+?)\s*#*\s*$")
_BOLD_LABEL = re.compile(
    r"^\s*\*\*\s*(?P<label>.+?)\s*\*\*\s*[:：]?\s*(?P<rest>.*?)\s*$"
)
_FENCE_OPEN = re.compile(r"^\s*(?P<mark>```|~~~)(?P<info>[^\n]*)$")
_SOURCE_LINE = re.compile(r"^\s*>\s*来源[:：]")
_MULTI_BLANK = re.compile(r"\n{3,}")
_IMAGE_MD = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_RESULT_LABEL = re.compile(r"^\s*(?:(?:改后|修改后)\s*)?(?:运行\s*)?(?:结果|输出)\s*[:：]\s*$")

EXERCISE_KEYWORDS = ("试一试", "上手练习", "动手练习", "课后练习", "综合练习", "练习")
_GO_LANG_PREFIX = "go"
_QUESTION_PREFIX = re.compile(r"^\s*(?:[-*]\s*)?题目\s*[:：]\s*(.*)$")
_REFERENCE_LINE = re.compile(r"^\s*(?:[-*]\s*)?(?:参考答案|参考要点|答案)\s*[:：]\s*(.*)$")


@dataclass(frozen=True, slots=True)
class ExerciseStarter:
    key: str
    title: str
    source: str
    question: str
    code: str
    language: str = "go"
    index: int = 0
    # Non-code (text/application) exercises carry the reference answer here so
    # the model grader can compare against it; Go exercises keep it empty.
    reference_answer: str = ""

    @property
    def label(self) -> str:
        source = (self.source or "").strip()
        if source and source != self.title:
            return f"{self.title}｜{source}"[:90]
        return self.title[:90]


def exercise_key_for(question: str) -> str:
    """Stable id for one exercise, derived from its statement (not the answer).

    Whitespace is removed before hashing so reformatting the prompt does not
    split the same exercise's submission history. Returns ``""`` only when there
    is no statement; callers that also lack starter code use a code-derived basis.
    """
    normalized = re.sub(r"\s+", "", question or "")
    if not normalized:
        return ""
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:12]


def _is_exercise_title(text: str) -> bool:
    normalized = (text or "").strip()
    return any(keyword in normalized for keyword in EXERCISE_KEYWORDS)


def question_for_display(question: str) -> str:
    """The statement as shown next to the editor.

    Extraction keeps every non-code line, so a note that wrote ``运行结果：``
    above an output fence leaves a label with nothing under it, and figures the
    note body already shows would render a second time inside the card. Both are
    dropped here. The stored question — and with it the exercise key, the
    submission history and the grading input — is deliberately left untouched.
    """
    kept: list[str] = []
    for line in (question or "").splitlines():
        cleaned = _IMAGE_MD.sub("", line).rstrip()
        if _RESULT_LABEL.match(cleaned):
            continue
        if line.strip() and not cleaned.strip():
            continue  # the line was nothing but a figure
        kept.append(cleaned)
    return _MULTI_BLANK.sub("\n\n", "\n".join(kept).strip())


def _clean_question(lines: list[str]) -> str:
    kept = [line for line in lines if not _SOURCE_LINE.match(line)]
    text = "\n".join(kept).strip()
    text = _MULTI_BLANK.sub("\n\n", text)
    return text[:4000]


def _split_text_exercise(lines: list[str]) -> tuple[str, str] | None:
    """Split a non-code exercise block into (question, reference answer).

    Only sections that explicitly declare a reference answer are extracted, so
    a conceptual paragraph under ``试一试`` without an answer is not mistaken
    for a gradeable question. The question keeps everything before the answer
    marker; the answer keeps everything from that marker onward (including any
    ``评分要点`` lines) so the grader can compare against the full key.
    """
    cleaned = [line for line in lines if not _SOURCE_LINE.match(line)]
    answer_at = next(
        (i for i, line in enumerate(cleaned) if _REFERENCE_LINE.match(line)),
        None,
    )
    if answer_at is None:
        return None
    question_lines: list[str] = []
    for line in cleaned[:answer_at]:
        match = _QUESTION_PREFIX.match(line)
        if match:
            if match.group(1).strip():
                question_lines.append(match.group(1).strip())
            continue
        question_lines.append(line)
    question = _MULTI_BLANK.sub("\n\n", "\n".join(question_lines).strip())[:4000]
    answer_lines: list[str] = []
    for index, line in enumerate(cleaned[answer_at:]):
        if index == 0:
            match = _REFERENCE_LINE.match(line)
            assert match is not None
            if match.group(1).strip():
                answer_lines.append(match.group(1).strip())
            continue
        answer_lines.append(line)
    reference = _MULTI_BLANK.sub("\n\n", "\n".join(answer_lines).strip())[:4000]
    if not question or not reference:
        return None
    return question, reference


def _is_go_fence(info: str) -> bool:
    lang = (info or "").strip().lower().split()[0] if (info or "").strip() else ""
    # ```go, ```golang and the note pipeline's ```go-change variants are all Go.
    return lang.startswith(_GO_LANG_PREFIX)


def extract_exercises(markdown: str) -> list[ExerciseStarter]:
    """Return every runnable Go starter block inside an exercise section.

    Sections start at an exercise heading (``### 试一试`` / ``## 练习``) or a
    bold label (``**试一试**``). An ATX-headed section ends at a heading of the
    same or higher level; a bold-labelled section ends at the next heading or
    bold label. Fenced content is never interpreted as a boundary. Exercise
    sections without a Go code block are skipped because this loop only grades
    executable submissions.
    """
    lines = (markdown or "").splitlines()
    exercises: list[ExerciseStarter] = []

    heading_titles: dict[int, str] = {}
    # Capture state. ``boundary_level`` is the ATX level that closes the block;
    # for a bold label there is no level, so any heading closes it.
    cap_title = ""
    cap_source = ""
    cap_boundary_level: int | None = None  # None => bold-label block
    cap_prose: list[str] = []
    cap_codes: list[tuple[str, str]] = []
    in_fence = False
    fence_mark = ""
    fence_lang = ""
    fence_body: list[str] = []

    def source_for(level: int | None) -> str:
        if level is None:
            for deeper in (3, 2, 1):
                if heading_titles.get(deeper):
                    return heading_titles[deeper]
            return ""
        for parent_level in range(level - 1, 0, -1):
            if heading_titles.get(parent_level):
                return heading_titles[parent_level]
        return ""

    def flush() -> None:
        nonlocal cap_title, cap_source, cap_boundary_level, cap_prose, cap_codes
        if not cap_title:
            return
        if not cap_codes:
            split = _split_text_exercise(cap_prose)
            if split is not None:
                text_question, reference = split
                exercises.append(
                    ExerciseStarter(
                        key=exercise_key_for(text_question),
                        title=cap_title,
                        source=cap_source,
                        question=text_question,
                        code="",
                        language="text",
                        index=0,
                        reference_answer=reference,
                    )
                )
            cap_title = ""
            cap_source = ""
            cap_boundary_level = None
            cap_prose = []
            cap_codes = []
            return
        question = _clean_question(cap_prose)
        for index, (lang, code) in enumerate(cap_codes):
            code = code.strip("\n")
            if not code.strip():
                continue
            basis = question or f"{cap_title}\n{cap_source}\n{code}"
            base_key = exercise_key_for(basis)
            key = f"{base_key}-{index}" if len(cap_codes) > 1 else base_key
            exercises.append(
                ExerciseStarter(
                    key=key,
                    title=cap_title,
                    source=cap_source,
                    question=question,
                    code=code,
                    language="go",
                    index=index,
                )
            )
        cap_title = ""
        cap_source = ""
        cap_boundary_level = None
        cap_prose = []
        cap_codes = []

    for raw_line in lines:
        line = raw_line
        fence_match = _FENCE_OPEN.match(line)
        if fence_match:
            mark = fence_match.group("mark")
            if not in_fence:
                in_fence = True
                fence_mark = mark
                fence_lang = fence_match.group("info")
                fence_body = []
            elif mark == fence_mark:
                # Fenced code is collected separately; it must not stay in the
                # question prose because the editable code is passed on its own.
                if cap_title and _is_go_fence(fence_lang):
                    cap_codes.append((fence_lang.strip(), "\n".join(fence_body)))
                in_fence = False
                fence_mark = ""
                fence_lang = ""
                fence_body = []
            else:
                fence_body.append(line)
            continue

        if in_fence:
            fence_body.append(line)
            continue

        heading = _HEADING.match(line)
        bold = _BOLD_LABEL.match(line)

        if heading:
            level = len(heading.group("hashes"))
            title = heading.group("title").strip()
            if cap_title and cap_boundary_level is not None and level <= cap_boundary_level:
                flush()
            elif cap_title and cap_boundary_level is None:
                flush()

            if not cap_title:
                if _is_exercise_title(title) and level <= 4:
                    cap_title = "练习" if "练习" in title and "试一试" not in title else "试一试"
                    cap_source = source_for(level) or title
                    cap_boundary_level = level
                    cap_prose = []
                    cap_codes = []
                else:
                    heading_titles[level] = title
                    # A new heading invalidates deeper stale titles.
                    for deeper in range(level + 1, 7):
                        heading_titles.pop(deeper, None)
            continue

        if bold:
            label = bold.group("label").strip()
            rest = bold.group("rest").strip()
            if cap_title and cap_boundary_level is None:
                flush()
            if not cap_title and _is_exercise_title(label):
                cap_title = "试一试" if "试一试" in label else "练习"
                cap_source = source_for(None)
                cap_boundary_level = None
                cap_prose = [rest] if rest else []
                cap_codes = []
            elif cap_title:
                cap_prose.append(line)
            continue

        if cap_title:
            cap_prose.append(line)

    if in_fence and cap_title and _is_go_fence(fence_lang):
        # Unterminated final fence: still recover the code rather than dropping it.
        cap_codes.append((fence_lang.strip(), "\n".join(fence_body)))
    flush()
    return exercises
