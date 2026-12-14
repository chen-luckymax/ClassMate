"""Machine-readable action list for a meeting note.

``note.md`` is what a person reads; this is what a program reads. The meeting
prompt asks for a ``## 待办`` section with one checkbox per item, so parsing is
narrow on purpose: a line that does not look like a checkbox is left out rather
than guessed into a task. An item with no owner or no deadline keeps the literal
「待确认」 the model was told to write, instead of inventing one.

There are two note shapes and therefore two collection paths:

* compact mode writes one document with a ``## 待办`` section, parsed by
  :func:`extract_actions`;
* per-section mode writes one slice per time window and no final 待办 section,
  so :func:`collect_actions_from_drafts` gathers the checkbox lines each slice
  was asked to emit, and :func:`render_actions_section` appends the merged list
  back into the assembled note. Both paths end at the same ``actions.json``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

from .utils import atomic_write_json

SECTION_TITLE = "待办"
PENDING = "待确认"

_HEADING = re.compile(r"^#{1,6}\s*(?P<title>[^\n#]+?)\s*$")
_CHECKBOX = re.compile(r"^\s*[-*+]\s*\[\s*\]\s*(?P<body>.+?)\s*$")
# The prompt asks for em dashes. Models drift to en dashes or a spaced hyphen,
# so those are accepted too. A hyphen with no spaces around it is left alone:
# "灰度-监控" is one item, not item + owner.
_SEPARATOR = re.compile(r"\s*(?:——|—|–|\s-\s)\s*")


def _section_body(markdown: str, title: str) -> str:
    """Body lines of the first section whose heading text equals ``title``."""
    lines = markdown.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        match = _HEADING.match(line)
        if match is None:
            continue
        if start is None:
            if match.group("title").strip() == title:
                start = index + 1
            continue
        return "\n".join(lines[start:index])
    if start is None:
        return ""
    return "\n".join(lines[start:])


def has_section(markdown: str, title: str = SECTION_TITLE) -> bool:
    """True when the document has a heading with exactly this text."""
    for line in markdown.splitlines():
        match = _HEADING.match(line)
        if match and match.group("title").strip() == title:
            return True
    return False


def _parse_checkbox_line(line: str) -> dict[str, str] | None:
    match = _CHECKBOX.match(line)
    if match is None:
        return None
    parts = [part.strip() for part in _SEPARATOR.split(match.group("body")) if part.strip()]
    if not parts:
        return None
    return {
        "item": parts[0],
        "owner": parts[1] if len(parts) > 1 else PENDING,
        "due": parts[2] if len(parts) > 2 else PENDING,
    }


def extract_checkboxes(markdown: str) -> list[dict[str, str]]:
    """Every checkbox line in ``markdown``, regardless of its section."""
    actions: list[dict[str, str]] = []
    for line in (markdown or "").splitlines():
        action = _parse_checkbox_line(line)
        if action is not None:
            actions.append(action)
    return actions


def extract_actions(markdown: str) -> list[dict[str, str]]:
    """Checkbox lines under ``## 待办`` → ``{item, owner, due}``."""
    return extract_checkboxes(_section_body(markdown, SECTION_TITLE))


def _item_key(action: dict[str, str]) -> str:
    # Whitespace/punctuation drift between slices ("切流 10%" vs "切流10%")
    # should not create two rows. Keep word characters only (CJK included).
    return re.sub(r"[\s\W_]+", "", action.get("item", "").lower(), flags=re.UNICODE)


def dedupe_actions(actions: Iterable[dict[str, str]]) -> list[dict[str, str]]:
    """Drop repeated items, keeping the first occurrence and its owner/due."""
    seen: set[str] = set()
    result: list[dict[str, str]] = []
    for action in actions:
        key = _item_key(action)
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(action)
    return result


def collect_actions_from_drafts(drafts: Iterable[Any]) -> list[dict[str, str]]:
    """Merge checkbox items across per-section drafts, de-duplicated."""
    merged: list[dict[str, str]] = []
    for draft in drafts:
        merged.extend(extract_checkboxes(getattr(draft, "markdown", "") or ""))
    return dedupe_actions(merged)


def render_actions_section(actions: list[dict[str, str]]) -> str:
    """Render the merged list back as the document's final ``## 待办`` section."""
    lines = [f"## {SECTION_TITLE}", ""]
    for action in actions:
        lines.append(f"- [ ] {action['item']} — {action['owner']} — {action['due']}")
    return "\n".join(lines)


def write_actions(path: Path, scenario_key: str, actions: list[dict[str, str]]) -> None:
    atomic_write_json(path, {"scenario": scenario_key, "actions": actions})
