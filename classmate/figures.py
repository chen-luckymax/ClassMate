"""Turn the note's own code into a picture.

The old path screenshotted the lecture and hoped a frame was legible. This does
the opposite: take the code the note already contains, render it deterministically,
and put the picture where the block was. No model draws anything, so a figure can
never disagree with the text next to it.

One section, one figure. A student reading "the three forms of for" should get
three pictures, each next to the form it explains — not one 40-line wall.
"""

from __future__ import annotations

import re
from pathlib import Path


CODE_BLOCK = re.compile(r"```([A-Za-z0-9_+-]*)\s*\n(.*?)```", re.S)
CHANGE_BLOCK = re.compile(r"```go-change\s*\n(.*?)```", re.S)
SECTION = re.compile(r"^##\s+(.+?)\s*$", re.M)
MAX_FIGURES = 10
MIN_LINES = 2

LANGS = {
    "go", "golang", "python", "java", "javascript", "js", "ts", "typescript",
    "sql", "bash", "shell", "c", "cpp", "rust", "ruby", "php", "kotlin", "swift",
}


def _section_before(markdown: str, offset: int) -> str:
    """Nearest '## ' heading above this block — used as the figure's title, so the
    picture is labelled with the same words the reader just saw."""
    title = ""
    for match in SECTION.finditer(markdown):
        if match.start() > offset:
            break
        title = match.group(1).strip()
    return title


def _display_code(code: str) -> str:
    """Drop package/import boilerplate and blank lines from a figure.

    The code runner still executes the full program; the reader only needs the
    part that teaches the idea. This is what the hand-made notes did, and it
    keeps a 20-line listing from swallowing a page.
    """
    kept: list[str] = []
    in_import = False
    for raw in code.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if stripped == "package main":
            continue
        if re.match(r"^import\s*\($", stripped):
            in_import = True
            continue
        if in_import:
            if stripped == ")":
                in_import = False
            continue
        if re.match(r'^import\s+"', stripped):
            continue
        if not stripped:
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n")


def _pick_blocks(markdown: str) -> list[tuple[int, int, str, str, str, str, int]]:
    """Return (start, end, kind, lang, code, section_title, number) for figures."""
    picked: list[tuple[int, int, str, str, str, str, int]] = []
    code_no = change_no = 0
    for match in CODE_BLOCK.finditer(markdown):
        lang = (match.group(1) or "").lower()
        code = match.group(2).rstrip("\n")
        if lang not in LANGS:
            continue
        if len([line for line in code.splitlines() if line.strip()]) < MIN_LINES:
            continue
        code_no += 1
        picked.append((match.start(), match.end(), "code", lang, code, _section_before(markdown, match.start()), code_no))
    for match in CHANGE_BLOCK.finditer(markdown):
        code = match.group(1).rstrip("\n")
        if len([line for line in code.splitlines() if line.strip()]) < MIN_LINES:
            continue
        change_no += 1
        picked.append((match.start(), match.end(), "change", "go", code, _section_before(markdown, match.start()), change_no))
    picked.sort()
    return picked[:MAX_FIGURES]


def render_note_figures(note_path: Path, work_dir: Path) -> list[Path]:
    """Render every code block to PNG and insert it just below its block."""
    from .code_image import render_code_image

    text = note_path.read_text(encoding="utf-8")
    blocks = _pick_blocks(text)
    if not blocks:
        return []

    image_dir = work_dir / "figures"
    image_dir.mkdir(parents=True, exist_ok=True)

    produced: list[Path] = []
    # Back to front so earlier offsets stay valid while inserting.
    for start, end, kind, lang, code, section, number in reversed(blocks):
        prefix = "code" if kind == "code" else "change_code"
        out = image_dir / f"{prefix}_{number:02d}.png"
        title = section or ("改后代码" if kind == "change" else f"代码 {number}")
        if kind == "change":
            title = f"改后：{section}" if section else "改后代码"
        try:
            render_code_image(
                _display_code(code),
                out,
                title=title,
                language="go" if lang == "golang" else lang,
                font_size=20,
                compact=(kind == "change"),
            )
        except Exception:
            continue
        produced.append(out)
        text = text[:end] + f"\n![]({out.relative_to(work_dir).as_posix()})\n" + text[end:]

    note_path.write_text(text, encoding="utf-8")
    return list(reversed(produced))
