"""Local full-screen capture for the web classroom.

The classroom "截图" entry used to open a ``getDisplayMedia`` picker, which
forced the learner to choose a screen/tab/window before anything could be
cropped. This module grabs the whole screen on the local machine with Pillow's
``ImageGrab``, converts it to RGB, scales it down to a side bound and returns a
JPEG data URL that feeds the existing crop -> OCR/VLM flow.

No browser interaction is required. If the capture itself fails (headless
session, missing GDI access, unsupported platform), a readable
:class:`ClassMateError` is raised so the API layer can surface the reason and
the frontend can fall back to uploading an image.
"""

from __future__ import annotations

import base64
import io
import logging
from typing import Any

from .core import ClassMateError

LOGGER = logging.getLogger("classmate.screen_shot")

#: Longest side after downscaling; keeps a 1080p screen at native sharpness so
#: the web viewport crop shown in the selection overlay stays close to 1:1.
DEFAULT_MAX_SIDE = 1920
#: JPEG quality trade-off: legible text, compact bytes.
JPEG_QUALITY = 80


def _grab_image() -> Any:
    """Call ``ImageGrab.grab``; isolated so tests can patch it.

    ``all_screens=True`` captures every monitor on Windows instead of only the
    primary one; older Pillow/platform combinations fall back to the default.
    """
    from PIL import ImageGrab

    try:
        return ImageGrab.grab(all_screens=True)
    except TypeError:
        return ImageGrab.grab()


def grab_screen_data_url(max_side: int = DEFAULT_MAX_SIDE) -> str:
    """Capture the full screen and return a ``data:image/jpeg;base64,...`` URL.

    Raises :class:`ClassMateError` with a readable message when the grab or
    encode fails. The returned image is always RGB and never exceeds
    ``max_side`` on its longest side.
    """
    try:
        image = _grab_image()
    except Exception as exc:  # noqa: BLE001 - translated into a readable API error
        LOGGER.warning("screen grab failed: %s", exc)
        raise ClassMateError(
            f"本机截屏失败：{exc}",
            code="screen_grab_failed",
            status_code=500,
            details={"reason": str(exc)},
        ) from exc

    try:
        image = image.convert("RGB")
        width, height = image.size
        longest = max(width, height)
        if longest > max_side and longest > 0:
            scale = max_side / longest
            image = image.resize(
                (max(1, round(width * scale)), max(1, round(height * scale))),
                _LANCZOS,
            )
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=JPEG_QUALITY, optimize=True)
        raw = buffer.getvalue()
    except Exception as exc:  # noqa: BLE001 - encode failure must not leak internals
        LOGGER.warning("screen shot encode failed: %s", exc)
        raise ClassMateError(
            f"截屏图片处理失败：{exc}",
            code="screen_encode_failed",
            status_code=500,
            details={"reason": str(exc)},
        ) from exc

    if not raw:
        raise ClassMateError("截屏内容为空", code="screen_grab_empty", status_code=500)

    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")


# Resample filter: Pillow 9.1+ exposes ``Image.Resample``; fall back to the
# legacy integer constant (LANCZOS = 1) on very old installs.
try:  # pragma: no cover - exercised through real Pillow environments
    from PIL.Image import Resample

    _LANCZOS = Resample.LANCZOS
except ImportError:  # pragma: no cover - very old Pillow
    _LANCZOS = 1
