"""Machine-readable action list for a meeting note.

``note.md`` is what a person reads; this is what a program reads. The meeting
prompt asks for a ``## 待办`` section with one checkbox per item, so the parse is
narrow on purpose: a line that does not look like a checkbox is left out rather
than guessed into a task. An item with no owner or no deadline keeps the literal
「待确认」 the model was told to write, instead of inventing one.
"""

from __future__ import annotations

import re
from pathlib import Path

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


def extract_actions(markdown: str) -> list[dict[str, str]]:
    """Checkbox lines under ``## 待办`` → ``{item, owner, due}``."""
    actions: list[dict[str, str]] = []
    for line in _section_body(markdown, SECTION_TITLE).splitlines():
        match = _CHECKBOX.match(line)
        if match is None:
            continue
        parts = [part.strip() for part in _SEPARATOR.split(match.group("body")) if part.strip()]
        if not parts:
            continue
        actions.append(
            {
                "item": parts[0],
                "owner": parts[1] if len(parts) > 1 else PENDING,
                "due": parts[2] if len(parts) > 2 else PENDING,
            }
        )
    return actions


def write_actions(path: Path, scenario_key: str, actions: list[dict[str, str]]) -> None:
    atomic_write_json(path, {"scenario": scenario_key, "actions": actions})
