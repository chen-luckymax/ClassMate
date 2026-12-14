from __future__ import annotations

from scripts.export_preview import inline


def test_preview_inlines_images_with_brackets_in_alt(tmp_path):
    image = tmp_path / "frame.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n")
    out = inline("![map[int]string 示例](frame.png)", tmp_path)
    assert "<figure>" in out
    assert "data:image/png;base64," in out
    assert "&lt;figure&gt;" not in out
