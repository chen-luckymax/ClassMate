from __future__ import annotations

import base64
from pathlib import Path

from classmate.rendering import render_note


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl1sAAAAASUVORK5CYII="
)


def test_render_note_escapes_model_html_and_keeps_code_fence(tmp_path: Path):
    note = tmp_path / "note.md"
    note.write_text(
        "开头 <script>alert(1)</script> [05:32]\n\n"
        "```html\n<div>code stays code</div>\n```\n",
        encoding="utf-8",
    )
    out = render_note(note, "run-1")
    assert "&lt;script>alert(1)&lt;/script>" in out
    assert "<script>" not in out
    assert "<div>code stays code</div>" in out
    assert '<a class="ts" href="?run=run-1&amp;t=332">05:32</a>' in out


def test_render_note_blocks_images_outside_run_directory(tmp_path: Path):
    note = tmp_path / "note.md"
    note.write_text("![secret](../secret.png)\n", encoding="utf-8")
    out = render_note(note, "run-1")
    assert "<img" not in out
    assert "blocked or missing image" in out


def test_render_note_keeps_approved_local_image_as_data_uri(tmp_path: Path):
    image_dir = tmp_path / "images"
    image_dir.mkdir()
    (image_dir / "frame.png").write_bytes(PNG_1X1)
    note = tmp_path / "note.md"
    note.write_text("![frame](images/frame.png)\n", encoding="utf-8")
    out = render_note(note, "run-1")
    assert '<img alt="frame" src="data:image/png;base64,' in out
    assert "images/frame.png" not in out
