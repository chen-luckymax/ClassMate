"""One presentation rule for a note, shared by every renderer.

A generated note carries the same example twice: the copyable code block and a
rendered screenshot of that code, then the printed output as a text block and a
screenshot of the same output. On screen that reads as "why is everything shown
twice". The learner's rule is simple and applies everywhere:

* the example is shown as **code** — the screenshot of the same code is dropped;
* the result is shown as the **picture** — the text copy of that output is dropped.

The web view and the Word export used to decide this separately and disagreed
with each other, so the rule lives here once and both call it. Nothing is written
back to ``note.md``: this is a render-time view, so old notes improve without
being regenerated.
"""

from __future__ import annotations

import re

FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})\s*([^\s`]*)")
IMAGE_LINE = re.compile(r"^!\[.*?\]\(([^)\n]+)\)\s*$")

CODE_LANGS = {"go", "golang"}
OUTPUT_LANGS = {"", "text", "plaintext", "console", "output", "shell"}

CODE_FIGURE = "figures/code_"
RUN_FIGURE = "figures/run_"
# How far below a fence its figure may sit. Generous enough for blank lines and
# a caption, short enough that an unrelated picture further down is never taken.
LOOKAHEAD = 8


def _closing_fence(lines: list[str], start: int, marker: str) -> int | None:
    for j in range(start + 1, len(lines)):
        if lines[j].strip().startswith(marker):
            return j
    return None


def _figure_after(lines: list[str], start: int, marker: str) -> int | None:
    """Index of the first figure line carrying ``marker`` just below ``start``."""
    for j in range(start, min(len(lines), start + LOOKAHEAD)):
        stripped = lines[j].strip()
        if not stripped:
            continue
        match = IMAGE_LINE.match(stripped)
        if match and marker in match.group(1).replace("\\", "/"):
            return j
        # Anything else means the example ended; a later picture is not its twin.
        if not stripped.startswith("!["):
            return None
    return None


def normalize_note_markdown(text: str) -> str:
    """Drop the duplicate half of an example/result pair. Order is preserved."""
    lines = text.split("\n")
    drop: set[int] = set()
    i = 0
    total = len(lines)
    while i < total:
        opened = FENCE_OPEN.match(lines[i])
        if not opened:
            i += 1
            continue
        marker, lang = opened.group(1), opened.group(2).strip().lower()
        close = _closing_fence(lines, i, marker)
        after = (close if close is not None else total - 1) + 1
        if lang in CODE_LANGS:
            figure = _figure_after(lines, after, CODE_FIGURE)
            if figure is not None:
                drop.add(figure)
        elif lang in OUTPUT_LANGS:
            figure = _figure_after(lines, after, RUN_FIGURE)
            if figure is not None:
                end = close if close is not None else total - 1
                drop.update(range(i, end + 1))
        i = after
    if not drop:
        return text
    return "\n".join(line for index, line in enumerate(lines) if index not in drop)
