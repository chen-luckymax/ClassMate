"""Section model for note reading: real ``##`` headings, clean fallbacks, cue-aligned times.

The web shell renders one section at a time, so a note read must expose:
* one entry per real ``##`` heading, carrying the section's full markdown;
* a short summary per section (never an ASR sentence);
* start/end aligned to transcript cues, with clean deterministic fallbacks;
* review sections (易错点/练习/小结 ...) merged into a non-timed review entry.
"""

from __future__ import annotations

import math
import re
from typing import Any

from .note_text import split_note_sections

_EPISODE_PREFIX_RE = re.compile(r"^\s*p\d+[^\s]*", re.IGNORECASE)
_LEADING_NUM_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)[、.．]\s*")
_REVIEW_MARKERS = ("易错", "练习", "复习", "小结", "总结", "复盘", "卡点", "补丁", "补充")
_CODE_RE = re.compile(r"`([^`]+)`")
_CJK_RUN_RE = re.compile(r"[一-鿿]{2,}")
_LATIN_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.]*")
_BIGRAM_RE = re.compile(r"[一-鿿]{2}")

_FALLBACK_SINGLE = "本课内容"


def episode_display_title(course: str, title: str) -> str:
    """Return the leaf episode name without the course name or episode-number prefix.

    ``course`` is kept separate on the payload, so the title only carries the
    section name. A stripped-out empty label falls back to the course name,
    then to ``本节内容``.
    """
    raw = str(title or "").strip()
    course_name = str(course or "").strip()
    if not raw:
        return course_name or "本节内容"
    text = raw
    if course_name and text.startswith(course_name):
        text = text[len(course_name):]
    text = _EPISODE_PREFIX_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" -·|")
    match = _LEADING_NUM_RE.match(text)
    if match:
        text = f"{match.group(1)}. " + text[match.end():].lstrip()
    text = text.strip(" -·|")
    if not text:
        return course_name or "本节内容"
    return text


# -- internal helpers ---------------------------------------------------------


def _tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for match in _LATIN_ID_RE.finditer(text):
        tokens.add(match.group(0).lower())
    for run in _CJK_RUN_RE.finditer(text):
        run_text = run.group(0)
        for bigram in _BIGRAM_RE.finditer(run_text):
            tokens.add(bigram.group(0))
    return tokens


def _same_token(left: str, right: str) -> bool:
    if left == right:
        return True
    # Prefix match for identifiers long enough to avoid short-token collisions.
    return len(left) >= 3 and len(right) >= 3 and (left.startswith(right) or right.startswith(left))


def _overlap(heading_tokens: set[str], body_tokens: set[str], cue_text: str) -> int:
    cue_tokens = _tokens(cue_text)
    heading_hits = sum(1 for token in heading_tokens if any(_same_token(token, cue) for cue in cue_tokens))
    body_hits = sum(1 for token in body_tokens if any(_same_token(token, cue) for cue in cue_tokens))
    return heading_hits * 3 + body_hits


def _section_tokens(section: dict[str, str]) -> tuple[set[str], set[str]]:
    heading_tokens = _tokens(section["title"])
    body_tokens = _tokens(section["markdown"])
    return heading_tokens, body_tokens


def _score_cue(heading_tokens: set[str], body_tokens: set[str], cue_text: str) -> int:
    return _overlap(heading_tokens, body_tokens, cue_text)


def _summary(markdown: str) -> str:
    lead_prefix = re.compile(r"^(怎么写|什么时候用|为什么这样|改了会怎样|一句话|为什么)[:：]\s*")
    for line in markdown.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("```") or line.startswith("!"):
            continue
        text = _CODE_RE.sub(lambda m: m.group(1), line)
        text = re.sub(r"\[\d{1,2}:\d{2}\]", "", text).strip()
        text = lead_prefix.sub("", text).strip()
        if not text:
            continue
        sentence = re.split(r"[。！？!?；;]", text)[0].strip()
        return sentence[:80]
    return ""


def _finite(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    if not number == number or number in (float("inf"), float("-inf")) or number < 0:
        return 0.0
    return number


def _total_duration(cues: list[dict[str, Any]], duration: float) -> float:
    if _finite(duration) > 0:
        return _finite(duration)
    if cues:
        return max(_finite(cue.get("end")) for cue in cues)
    return 0.0


def _is_review(title: str) -> bool:
    return any(marker in title for marker in _REVIEW_MARKERS)


# -- heading-based sections ----------------------------------------------------


def _anchors_for(content: list[dict[str, Any]], cues: list[dict[str, Any]]) -> list[int | None]:
    anchors: list[int | None] = []
    previous = -1
    for section in content:
        heading_tokens, body_tokens = _section_tokens(section)
        best_index: int | None = None
        best_score = 0
        for index, cue in enumerate(cues):
            if index <= previous:
                continue
            score = _score_cue(heading_tokens, body_tokens, str(cue.get("text") or ""))
            if score > best_score:
                best_score = score
                best_index = index
        if best_score <= 0:
            anchors.append(None)
        else:
            anchors.append(best_index)
            previous = int(best_index)
    return anchors


def _sections_from_headings(
    heading_sections: list[dict[str, str]],
    cues: list[dict[str, Any]],
    duration: float,
) -> list[dict[str, Any]]:
    content: list[dict[str, Any]] = []
    review_markdown: list[str] = []
    for index, section in enumerate(heading_sections):
        entry = {
            "id": f"section_{index + 1}",
            "title": section["title"].strip(),
            "start": 0.0,
            "end": 0.0,
            "markdown": section["markdown"],
            "summary": _summary(section["markdown"]),
            "timed": True,
        }
        if _is_review(entry["title"]):
            review_markdown.append(section["markdown"])
        else:
            content.append(entry)

    timed: list[dict[str, Any]] = []
    if content:
        anchors = _anchors_for(content, cues)
        total = _total_duration(cues, duration)
        if cues and all(anchor is not None for anchor in anchors):
            for index, entry in enumerate(content):
                if index == 0:
                    entry["start"] = 0.0
                else:
                    entry["start"] = _finite(cues[anchors[index]]["start"])  # type: ignore[index]
                if index < len(content) - 1:
                    entry["end"] = _finite(cues[anchors[index + 1]]["start"])  # type: ignore[index]
                else:
                    entry["end"] = total
                timed.append(entry)
        else:
            # No reliable cue match: split the remaining duration evenly.
            slot = total / len(content) if content else total
            for index, entry in enumerate(content):
                entry["start"] = round(slot * index, 2)
                entry["end"] = round(slot * (index + 1), 2)
                timed.append(entry)

    if review_markdown:
        timed.append(
            {
                "id": "section_review",
                "title": "复习：易错点与练习",
                "start": 0.0,
                "end": 0.0,
                "markdown": "\n".join(review_markdown),
                "summary": "本节汇总易错点与随堂练习，可回看对应小节。",
                "timed": False,
            }
        )
    return timed


# -- fallback sections ---------------------------------------------------------


def _valid_boundary(start: Any, end: Any) -> tuple[float, float] | None:
    try:
        if isinstance(start, bool) or isinstance(end, bool):
            return None
        start_val = 0.0 if start in (None, "") else float(start)
        end_val = 0.0 if end in (None, "") else float(end)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(start_val) or not math.isfinite(end_val):
        return None
    return start_val, end_val


def _sections_from_fallback(
    markdown: str,
    cues: list[dict[str, Any]],
    duration: float,
    timeline_sections: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    total = _total_duration(cues, duration)
    raw: list[dict[str, Any]] = []
    for sec in (timeline_sections or []):
        if not isinstance(sec, dict):
            continue
        boundaries = _valid_boundary(sec.get("start"), sec.get("end"))
        if boundaries is not None:
            raw.append(sec)
    if not raw:
        return [
            {
                "id": "section_1",
                "title": _FALLBACK_SINGLE,
                "start": 0.0,
                "end": total,
                "markdown": markdown,
                "summary": _summary(markdown),
                "timed": bool(cues),
            }
        ]
    multi = len(raw) > 1
    sections: list[dict[str, Any]] = []
    for index, sec in enumerate(raw):
        title = _FALLBACK_SINGLE if not multi else f"第 {index + 1} 节"
        boundaries = _valid_boundary(sec.get("start"), sec.get("end")) or (0.0, 0.0)
        sections.append(
            {
                "id": str(sec.get("id") or f"section_{index + 1}"),
                "title": title,
                "start": boundaries[0],
                "end": boundaries[1],
                "markdown": "",
                "summary": "",
                "timed": True,
            }
        )
    return sections


# -- public entry point --------------------------------------------------------


def build_sections(
    markdown: str,
    cues: list[dict[str, Any]],
    *,
    duration: float = 0.0,
    timeline_sections: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Build the note's section list from normalized note markdown and cues.

    Preference order: real ``##`` headings → timeline sections (clean titles) →
    a single ``本课内容`` entry. Review headings are merged into one timed=False
    review entry.
    """
    parts = split_note_sections(markdown)
    heading_sections = parts["sections"]
    if heading_sections:
        return _sections_from_headings(heading_sections, cues, duration)
    return _sections_from_fallback(markdown, cues, duration, timeline_sections)
