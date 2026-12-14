"""Patch bookkeeping shared by live capture and per-segment help.

A patch is not a chat message. It is a small, dated block that lands in
`patches.md` and in `note.md`, so the student can find it after the lecture
without scrolling a conversation. The marker is stable because generated notes
are appended to, not rebuilt, when a patch arrives.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from .utils import atomic_write_text


PATCH_MARKER = "## 我卡住的地方（补丁）"


def _stamp() -> str:
    return datetime.now().strftime("%H:%M")


def _clock() -> str:
    return datetime.now().strftime("%H:%M:%S")


def append_patch(
    out_dir: str | Path,
    answer: str,
    question: str = "",
    *,
    source: str = "",
) -> Path:
    """Append a dated block to patches.md. Never overwrites earlier patches."""
    out = Path(out_dir)
    asked = question.strip() or "这一段"
    prefix = f"[{source}] " if source.strip() else ""
    path = out / "patches.md"
    block = f"## {_clock()} 我卡住的地方：{prefix}{asked}\n\n{answer.strip()}\n\n"
    try:
        previous = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        previous = ""
    path.write_text((previous.rstrip() + "\n\n" if previous.strip() else "") + block, encoding="utf-8")
    return path


def append_patch_to_note(
    out_dir: str | Path,
    answer: str,
    question: str = "",
    *,
    source: str = "",
    heading: str = "### 补丁",
) -> Path | None:
    """Append the same block to note.md under one stable marker."""
    note_path = Path(out_dir) / "note.md"
    if not note_path.exists():
        return None
    text = note_path.read_text(encoding="utf-8").rstrip()
    if PATCH_MARKER not in text:
        text += f"\n\n---\n\n{PATCH_MARKER}\n"
    asked = question.strip() or "这一段"
    prefix = f"[{source}] " if source.strip() else ""
    text += f"\n{heading} · {_stamp()} {prefix}{asked}\n\n{answer.strip()}\n"
    atomic_write_text(note_path, text + "\n")
    return note_path


def refresh_docx(note_path: str | Path | None) -> Path | None:
    """Keep an existing Word copy in sync. No docx yet means no docx to refresh."""
    if not note_path:
        return None
    note = Path(note_path)
    docx = note.with_suffix(".docx")
    if not docx.exists():
        return None
    try:
        from .docx_export import note_to_docx

        note_to_docx(note, docx)
    except Exception:
        # A failed refresh must not lose the Markdown patch that is already safe.
        return None
    return docx
