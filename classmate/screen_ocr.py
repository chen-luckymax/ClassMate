"""OCR helper for the desktop pet's "point at the screen" question flow."""

from __future__ import annotations

import uuid
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _runner():
    from .visual import OCRRunner

    return OCRRunner(enabled=True)


def ocr_image_file(path: str | Path) -> tuple[str, str]:
    """Return ``(text, error)`` for one saved region image."""
    target = Path(path)
    if not target.is_file():
        return "", "截图文件不存在"
    runner = _runner()
    if not runner.available:
        return "", runner.error or "OCR 引擎不可用"
    text, lines, _confidence, error = runner.run(target)
    text = str(text or "").strip()
    if not text and lines:
        text = "\n".join(str(line).strip() for line in lines if str(line).strip())
    if not text:
        return "", error or "没看清框里的字，框紧一点再试一次"
    return text, ""


def save_pixmap_temp(pixmap, data_dir: str | Path | None = None) -> tuple[Path | None, str]:
    """Save a crop on the UI thread so the OCR worker only touches the PNG."""
    if pixmap is None or pixmap.isNull() or pixmap.width() < 4 or pixmap.height() < 4:
        return None, "框选区域太小了"
    base = Path(data_dir) if data_dir else Path.cwd()
    temp_dir = base / "tmp"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        temp_dir = Path.cwd()
    path = temp_dir / f"pet_pick_{uuid.uuid4().hex}.png"
    if not pixmap.save(str(path), "PNG"):
        return None, "截图保存失败"
    return path, ""


def ocr_pixmap(pixmap, data_dir: str | Path | None = None) -> tuple[str, str]:
    """Save a Qt pixmap to a temp PNG and OCR it, then remove the temp file."""
    path, error = save_pixmap_temp(pixmap, data_dir)
    if path is None:
        return "", error
    try:
        return ocr_image_file(path)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass