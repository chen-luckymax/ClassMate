from __future__ import annotations

import base64
import html
import re
from pathlib import Path

from .note_text import normalize_note_markdown
from .utils import escape_model_html, parse_timestamp, sanitize_html


def image_data_uri(path: Path) -> str:
    suffix = path.suffix.lower()
    mime = "image/png" if suffix == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def render_markdown(text: str, *, base_dir: Path, run_id: str) -> str:
    """Render note Markdown (or one slice of it) with local images and time links.

    ``base_dir`` is the folder that relative image paths resolve against, so a
    single section can be rendered without rewriting the note file.
    """
    text = normalize_note_markdown(text)
    text = re.sub(r'<a id="[^"]+"></a>', "", text)

    def image_repl(match: re.Match[str]) -> str:
        alt = match.group(1)
        rel = match.group(2).strip()
        base = base_dir.resolve()
        path = (base / rel).resolve()
        if not path.is_file() or (path != base and base not in path.parents):
            return f'<span class="missing">[blocked or missing image: {html.escape(rel)}]</span>'
        return f'<img alt="{html.escape(alt)}" src="{image_data_uri(path)}" />'

    def time_repl(match: re.Match[str]) -> str:
        stamp = match.group(1)
        seconds = int(parse_timestamp(stamp))
        return f'<a class="ts" href="?run={html.escape(run_id)}&t={seconds}">{stamp}</a>'

    parts = re.split(r"(```.*?```)", text, flags=re.S)
    for idx, part in enumerate(parts):
        if part.startswith("```"):
            continue
        part = escape_model_html(part)
        part = re.sub(r"!\[(.*?)\]\(([^)\n]+)\)", image_repl, part)
        part = re.sub(r"\[([0-9]{1,2}:[0-9]{2}(?::[0-9]{2})?)\]", time_repl, part)
        parts[idx] = sanitize_html(part)
    return "".join(parts)


def render_note(note_path: Path, run_id: str) -> str:
    return render_markdown(
        note_path.read_text(encoding="utf-8"),
        base_dir=note_path.parent,
        run_id=run_id,
    )
