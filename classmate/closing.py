"""Cross-section closing blocks for long, per-section course notes.

Short lessons are written as one document and the compact validator demands a
final 易错点 / 练习. Long lessons fall back to one model call per slice, so the
assembled note only contains per-section 会踩的坑 / 试一试 and never gets the
cross-lesson summary. This module collects the deterministic part — the traps
each slice already stated — without asking another model to rewrite them, which
keeps names and compiler errors grounded in the source. The synthesized
exercise is generated separately by :class:`~classmate.teacher.Teacher`.

The parsing here is deliberately narrow: the per-section prompt asks for a
bold label (``**会踩的坑**``), but models drift to ATX headings. Fenced code is
skipped so a shell comment (``# ...``) or asterisks inside an error block are not
mistaken for section boundaries.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable

from .utils import format_timestamp, truncate_text

_HEADING = re.compile(r"^#{1,6}\s+(?P<title>.+?)\s*#*\s*$")
_BOLD_LABEL = re.compile(
    r"^\s*\*\*\s*(?P<label>.+?)\s*\*\*\s*[:：]?\s*(?P<rest>.*?)\s*$"
)
_FENCE = re.compile(r"^\s*(?:```|~~~)")
# A slice that had no real error is told to say so explicitly. Those lines are
# not traps and must not be aggregated into a final list of pitfalls.
_PLACEHOLDER_HINT = ("没有真实报错", "没有报错", "暂无报错", "本节没有", "没有可")


@dataclass(frozen=True, slots=True)
class LabeledBlock:
    body: str
    source: str
    start: float


def _label_matches(label: str, keywords: Iterable[str]) -> bool:
    normalized = label.strip().strip("：:").strip()
    return any(keyword and keyword in normalized for keyword in keywords)


def _is_empty_placeholder(body: str) -> bool:
    compact = re.sub(r"[\s\W_]+", "", body, flags=re.UNICODE)
    if not compact:
        return True
    if len(compact) <= 14 and any(hint in body for hint in _PLACEHOLDER_HINT):
        return True
    return False


def extract_labeled_blocks(markdown: str, keywords: Iterable[str]) -> list[str]:
    """Bodies under labels/headings matching ``keywords``, in document order.

    A block ends at the next bold label or ATX heading. Content inside fenced
    code blocks is treated as body, never as a boundary.
    """
    keywords = tuple(keywords)
    lines = (markdown or "").splitlines()
    blocks: list[str] = []
    current: list[str] | None = None
    in_fence = False

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        body = "\n".join(current).strip()
        if body and not _is_empty_placeholder(body):
            blocks.append(body)
        current = None

    for line in lines:
        if _FENCE.match(line):
            if current is not None:
                current.append(line)
            in_fence = not in_fence
            continue
        if in_fence:
            if current is not None:
                current.append(line)
            continue

        heading = _HEADING.match(line)
        bold = _BOLD_LABEL.match(line)
        if heading:
            flush()
            if _label_matches(heading.group("title"), keywords):
                current = []
            continue
        if bold:
            flush()
            if _label_matches(bold.group("label"), keywords):
                current = []
                rest = bold.group("rest").strip()
                if rest:
                    current.append(rest)
            continue
        if current is not None:
            current.append(line)

    flush()
    return blocks


def _similarity_key(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text.lower(), flags=re.UNICODE)


def _is_duplicate(a: str, b: str) -> bool:
    """Exact normalization, or near-identical wording for non-trivial blocks."""
    key_a, key_b = _similarity_key(a), _similarity_key(b)
    if not key_a or not key_b:
        return True
    if key_a == key_b:
        return True
    # Very short lines ("下标从 0 开始") only collapse on exact equality;
    # otherwise SequenceMatcher merges unrelated one-liners. Fourteen word
    # characters is roughly a full trap sentence in Chinese.
    if min(len(key_a), len(key_b)) < 14:
        return False
    return SequenceMatcher(None, key_a, key_b).ratio() >= 0.88


def collect_labeled_blocks(
    drafts: Iterable[object], keywords: Iterable[str]
) -> list[LabeledBlock]:
    """Collect matching blocks across section drafts, de-duplicated first-seen."""
    items: list[LabeledBlock] = []
    for draft in drafts:
        markdown = str(getattr(draft, "markdown", "") or "")
        source = str(getattr(draft, "title", "") or "未命名小节")
        start = float(getattr(draft, "start", 0.0) or 0.0)
        for body in extract_labeled_blocks(markdown, keywords):
            if any(_is_duplicate(existing.body, body) for existing in items):
                continue
            items.append(LabeledBlock(body=body, source=source, start=start))
    return items


def render_labeled_section(items: list[LabeledBlock], title: str) -> str:
    """Render collected blocks as one top-level section with per-block sources."""
    lines = [f"## {title}", ""]
    for item in items:
        lines.append(item.body.strip())
        lines.append("")
        lines.append(f"> 来源：{item.source} · {format_timestamp(item.start)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def has_section_containing(markdown: str, keyword: str) -> bool:
    """True when an ATX heading contains ``keyword`` (bold labels do not count)."""
    for line in (markdown or "").splitlines():
        match = _HEADING.match(line)
        if match and keyword in match.group("title"):
            return True
    return False


def insert_before_heading(note: str, section: str, before_keyword: str = "自动质检") -> str:
    """Insert ``section`` before the machine-summary heading, or at the end.

    The assembled long note ends with an "自动质检与边界" appendix. A reader's
    summary section must not land after that machine block, so insert before it
    when present.
    """
    body = section.strip()
    if not body:
        return note
    lines = note.splitlines()
    insert_at: int | None = None
    for index, line in enumerate(lines):
        match = _HEADING.match(line)
        if match and before_keyword in match.group("title"):
            insert_at = index
            break
    if insert_at is None:
        return note.rstrip() + "\n\n" + body + "\n"
    before = "\n".join(lines[:insert_at]).rstrip()
    after = "\n".join(lines[insert_at:]).lstrip()
    return f"{before}\n\n{body}\n\n{after}".rstrip() + "\n"


def synthesis_material(
    drafts: Iterable[object], *, per_draft_chars: int = 1400, max_chars: int = 12000
) -> str:
    """Bounded per-section note text used to ground the synthesized exercise."""
    parts: list[str] = []
    for draft in drafts:
        title = str(getattr(draft, "title", "") or "未命名小节")
        start = float(getattr(draft, "start", 0.0) or 0.0)
        markdown = truncate_text(
            str(getattr(draft, "markdown", "") or ""), per_draft_chars
        )
        parts.append(f"### {title} [{format_timestamp(start)}]\n{markdown}")
    return truncate_text("\n\n".join(parts), max_chars)


def strip_section_heading(markdown: str, title: str) -> str:
    """Drop a model-emitted top heading for ``title`` so the caller adds one."""
    lines = (markdown or "").strip().splitlines()
    if lines and _HEADING.match(lines[0]):
        heading = _HEADING.match(lines[0]).group("title")  # type: ignore[union-attr]
        if title in heading:
            lines = lines[1:]
    return "\n".join(lines).strip()
