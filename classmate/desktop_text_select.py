"""Read the real on-screen selection through UI Automation.

This module deliberately never steals focus, moves the cursor, or synthesizes
keyboard/mouse input. It only asks the focused control for its current
selection (``TextPattern.GetSelection`` → ``TextPatternRange.GetText``) or, when
that is unavailable, its ``Value``. A missing/empty selection returns an honest
plain-language hint instead of silently falling back to an OCR screenshot.

The clipboard fallback is read-only (``OpenClipboard``/``GetClipboardData``); it
never presses Ctrl+C. It is opt-in because the learner must choose to allow it.
"""

from __future__ import annotations

import ctypes
import logging
import os
from dataclasses import dataclass
from typing import Any

LOGGER = logging.getLogger(__name__)

# Source labels recorded on the focus result, kept stable for tests/UI.
SOURCE_UIA_SELECTION = "uia_selection"
SOURCE_UIA_VALUE = "uia_value"
SOURCE_CLIPBOARD = "clipboard"

NO_SELECTION_HINT = "先选中文字再点；或改用截图框选"


@dataclass(frozen=True)
class SelectionResult:
    """One read of the current selection.

    ``text`` is cleaned; empty means nothing was readable. ``source`` records
    which channel produced it, and ``note`` carries a user-facing hint when the
    read failed or was empty.
    """

    text: str
    source: str
    note: str = ""

    @property
    def has_text(self) -> bool:
        return bool(self.text.strip())


def _focused_control() -> Any | None:
    """Resolve the UIA focused control; isolated so tests can fake it."""
    import uiautomation as auto  # type: ignore

    return auto.GetFocusedControl()


def _selection_text(control: Any) -> tuple[str, str]:
    """Return ``(text, source)`` from one control, trying TextPattern then Value."""
    try:
        text_pattern = control.GetTextPattern()
    except Exception:
        text_pattern = None
    if text_pattern is not None:
        try:
            ranges = text_pattern.GetSelection()
        except Exception:
            ranges = []
        parts: list[str] = []
        for rng in ranges or []:
            try:
                parts.append(str(rng.GetText() or ""))
            except Exception:
                continue
        joined = "\n".join(part for part in parts if part.strip())
        if joined.strip():
            return joined, SOURCE_UIA_SELECTION
    try:
        value_pattern = control.GetValuePattern()
    except Exception:
        value_pattern = None
    if value_pattern is not None:
        try:
            value = str(value_pattern.Value or "")
        except Exception:
            value = ""
        if value.strip():
            return value, SOURCE_UIA_VALUE
    return "", ""


def read_clipboard_text() -> str:
    """Read the current clipboard text without any key injection (read-only)."""
    if os.name != "nt":
        return ""
    user32 = ctypes.windll.user32
    CF_UNICODETEXT = 13
    kernel32 = ctypes.windll.kernel32
    try:
        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return ""
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.restype = ctypes.c_int
            locked = kernel32.GlobalLock(ctypes.c_void_p(handle))
            if not locked:
                return ""
            try:
                size = kernel32.GlobalSize(ctypes.c_void_p(handle))
                raw = ctypes.create_unicode_buffer(max(1, size // 2))
                ctypes.memmove(raw, locked, min(size, (len(raw) - 1) * 2))
                return str(raw.value)
            finally:
                kernel32.GlobalUnlock(ctypes.c_void_p(handle))
        finally:
            user32.CloseClipboard()
    except Exception:
        LOGGER.debug("clipboard read failed", exc_info=True)
        return ""


def read_selected_text(*, allow_clipboard_fallback: bool = False) -> SelectionResult:
    """Read the focused control's current selection.

    Without an explicit opt-in the clipboard is never touched. A missing
    selection returns :data:`NO_SELECTION_HINT` so the UI can guide the learner
    instead of running an OCR on a region they did not box.
    """
    if os.name != "nt":
        return SelectionResult("", "", "当前系统不支持 UIA 读取真实选中文字")
    try:
        control = _focused_control()
    except Exception as exc:
        LOGGER.debug("UIA focused control unavailable: %s", exc)
        return SelectionResult("", "", f"读不到当前选中文字：{type(exc).__name__}；{NO_SELECTION_HINT}")
    if control is None:
        return SelectionResult("", "", NO_SELECTION_HINT)

    text, source = "", ""
    try:
        text, source = _selection_text(control)
    except Exception as exc:
        LOGGER.debug("UIA selection read failed: %s", exc)
        return SelectionResult("", "", f"选中文字读取失败：{type(exc).__name__}；{NO_SELECTION_HINT}")

    if not text.strip() and allow_clipboard_fallback:
        text = read_clipboard_text()
        if text.strip():
            source = SOURCE_CLIPBOARD

    cleaned = " ".join(text.split())
    if not cleaned:
        return SelectionResult("", "", NO_SELECTION_HINT)
    return SelectionResult(text=cleaned, source=source, note="")
