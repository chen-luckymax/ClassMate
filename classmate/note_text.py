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
FENCE_MARK = re.compile(r"^\s*(`{3,}|~{3,})")
SECTION_HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
IMAGE_LINE = re.compile(r"^!\[.*?\]\(([^)\n]+)\)\s*$")

CODE_LANGS = {"go", "golang", "go-change", "golang-change"}
OUTPUT_LANGS = {"", "text", "plaintext", "console", "output", "shell"}

# Both the original example and the "改后" variant carry the same pair. The
# variant filenames start with ``change_`` (``change_code_`` / ``change_run_``),
# which is exactly the pair that used to slip through and appear twice.
CODE_FIGURE_MARKERS = ("figures/code_", "figures/change_code_")
RUN_FIGURE_MARKERS = ("figures/run_", "figures/change_run_")
# How far below a fence its figure may sit. Generous enough for blank lines and
# a caption, short enough that an unrelated picture further down is never taken.
LOOKAHEAD = 8


def _closing_fence(lines: list[str], start: int, marker: str) -> int | None:
    for j in range(start + 1, len(lines)):
        if lines[j].strip().startswith(marker):
            return j
    return None


def _figure_after(lines: list[str], start: int, markers: tuple[str, ...]) -> int | None:
    """Index of the first figure line carrying one of ``markers`` just below ``start``."""
    for j in range(start, min(len(lines), start + LOOKAHEAD)):
        stripped = lines[j].strip()
        if not stripped:
            continue
        match = IMAGE_LINE.match(stripped)
        if match and any(marker in match.group(1).replace("\\", "/") for marker in markers):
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
            figure = _figure_after(lines, after, CODE_FIGURE_MARKERS)
            if figure is not None:
                drop.add(figure)
        elif lang in OUTPUT_LANGS:
            figure = _figure_after(lines, after, RUN_FIGURE_MARKERS)
            if figure is not None:
                end = close if close is not None else total - 1
                drop.update(range(i, end + 1))
        i = after
    if not drop:
        return text
    return "\n".join(line for index, line in enumerate(lines) if index not in drop)


def split_note_sections(text: str) -> dict[str, object]:
    """Split a note into a preamble and ``##`` sections for one-at-a-time reading.

    A 15-minute lesson easily runs to 300+ lines; scrolling that on screen is
    tiring even when every line is useful. Headings inside fenced code are
    ignored, so a Go comment starting with ``##`` never starts a section.
    Returns ``{"preamble": str, "sections": [{"title": str, "markdown": str}]}``.
    """
    lines = (text or "").split("\n")
    preamble: list[str] = []
    sections: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    fence: str = ""
    for line in lines:
        if fence:
            if line.strip().startswith(fence):
                fence = ""
        else:
            opened = FENCE_MARK.match(line)
            if opened:
                fence = opened.group(1)[0] * len(opened.group(1))
            else:
                heading = SECTION_HEADING.match(line)
                if heading:
                    current = {"title": heading.group(1).strip(), "markdown": line + "\n"}
                    sections.append(current)
                    continue
        if current is None:
            preamble.append(line)
        else:
            current["markdown"] += line + "\n"
    return {
        "preamble": "\n".join(preamble).strip(),
        "sections": sections,
    }
