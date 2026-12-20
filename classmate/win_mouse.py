"""Centralized real mouse/keyboard injection for ClassMate self-check scripts.

Real OS input is disabled by default so the self-check never steals the user's
cursor or synthesizes clicks while the user is working. Opt in explicitly with
the environment variable ``CLASSMATE_ALLOW_REAL_MOUSE=1``.

All Win32 ``SetCursorPos`` / ``mouse_event`` / ``keybd_event`` / ``SendInput``
calls live in this module; scripts must not invoke them directly. When the gate
is closed, every injection helper raises :class:`RealMouseDisabledError`, so a
skipped real-input step can be reported as SKIP instead of FAIL.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import platform
import time
from ctypes import wintypes

ENV_ALLOW = "CLASSMATE_ALLOW_REAL_MOUSE"

IS_WINDOWS = platform.system() == "Windows"

# mouse_event button flags (kept local so callers never reach for the raw API).
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010

# keybd_event flags
_KEYEVENTF_KEYUP = 0x0002

_BUTTON_FLAGS: dict[str, tuple[int, int]] = {
    "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
    "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
}


def real_mouse_enabled() -> bool:
    """True only when ``CLASSMATE_ALLOW_REAL_MOUSE`` is exactly ``"1"``."""
    return os.environ.get(ENV_ALLOW) == "1"


class RealMouseDisabledError(RuntimeError):
    """Raised when a real injection helper runs while the gate is closed."""


def _require_enabled(action: str) -> None:
    if not real_mouse_enabled():
        raise RealMouseDisabledError(
            f"真实鼠标/键盘注入已关闭（{action}）；如需真实点击/拖拽/热键，"
            f"设置环境变量 {ENV_ALLOW}=1"
        )


def _user32():
    return ctypes.windll.user32


def get_cursor_pos() -> tuple[int, int] | None:
    """Current cursor position, or ``None`` when unavailable / non-Windows."""
    if not IS_WINDOWS:
        return None
    point = wintypes.POINT()
    if not _user32().GetCursorPos(ctypes.byref(point)):
        return None
    return int(point.x), int(point.y)


def set_cursor_pos(x: int, y: int) -> bool:
    """Move the OS cursor; gated by :func:`real_mouse_enabled`."""
    _require_enabled("set_cursor_pos")
    return bool(_user32().SetCursorPos(int(x), int(y)))


@contextlib.contextmanager
def save_cursor_position():
    """Save the cursor position on entry; restore it in ``finally`` even on error.

    Yields the saved ``(x, y)`` tuple, or ``None`` when the position could not
    be read (non-Windows / API failure). On exit the OS cursor is moved back to
    the saved position; if saving failed, nothing is restored.
    """
    saved = get_cursor_pos()
    try:
        yield saved
    finally:
        if saved is not None and IS_WINDOWS:
            set_cursor_pos(saved[0], saved[1])


def mouse_down(button: str = "left") -> None:
    """Press a physical mouse button; gated by :func:`real_mouse_enabled`."""
    _require_enabled("mouse_down")
    down_flag, _ = _BUTTON_FLAGS[button]
    _user32().mouse_event(down_flag, 0, 0, 0, 0)


def mouse_up(button: str = "left") -> None:
    """Release a physical mouse button; gated by :func:`real_mouse_enabled`."""
    _require_enabled("mouse_up")
    _, up_flag = _BUTTON_FLAGS[button]
    _user32().mouse_event(up_flag, 0, 0, 0, 0)


def real_click(
    x: int,
    y: int,
    *,
    move_delay: float = 0.2,
    down_delay: float = 0.08,
) -> bool:
    """Real left click at ``(x, y)``; cursor restored on exit.

    Raises :class:`RealMouseDisabledError` when the gate is closed.
    """
    _require_enabled("real_click")
    with save_cursor_position():
        set_cursor_pos(x, y)
        time.sleep(move_delay)
        mouse_down("left")
        time.sleep(down_delay)
        mouse_up("left")
    return True


def real_drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    *,
    steps: int = 10,
    press_delay: float = 0.2,
    step_delay: float = 0.03,
    release_delay: float = 0.14,
) -> bool:
    """Real OS drag: press at start, step toward end, release at end.

    The cursor is restored on exit; the button is released in ``finally`` even
    when the drag body raises. Raises :class:`RealMouseDisabledError` when the
    gate is closed.
    """
    _require_enabled("real_drag")
    with save_cursor_position():
        set_cursor_pos(start_x, start_y)
        time.sleep(press_delay)
        mouse_down("left")
        try:
            for step in range(1, steps + 1):
                set_cursor_pos(
                    int(round(start_x + (end_x - start_x) * step / steps)),
                    int(round(start_y + (end_y - start_y) * step / steps)),
                )
                time.sleep(step_delay)
            time.sleep(release_delay)
        finally:
            mouse_up("left")
    return True


def key_down(vk: int) -> None:
    """Press a virtual-key code; gated by :func:`real_mouse_enabled`."""
    _require_enabled("key_down")
    _user32().keybd_event(int(vk), 0, 0, 0)


def key_up(vk: int) -> None:
    """Release a virtual-key code; gated by :func:`real_mouse_enabled`."""
    _require_enabled("key_up")
    _user32().keybd_event(int(vk), 0, _KEYEVENTF_KEYUP, 0)


def real_key(vk: int, *, hold: float = 0.06) -> bool:
    """Real single key press (down/up) for a virtual-key code."""
    _require_enabled("real_key")
    key_down(vk)
    time.sleep(hold)
    key_up(vk)
    return True


def hotkey_combo(*vks: int, hold: float = 0.06) -> bool:
    """Real modifier combo: press keys in order, release in reverse order.

    Mirrors the original Ctrl+Alt+C flow: modifiers down first, then the last
    key, then release back to front. Raises :class:`RealMouseDisabledError`
    when the gate is closed.
    """
    _require_enabled("hotkey_combo")
    pressed: list[int] = []
    try:
        for vk in vks:
            key_down(vk)
            pressed.append(vk)
            time.sleep(0.05)
        time.sleep(hold)
    finally:
        for vk in reversed(pressed):
            key_up(vk)
            time.sleep(0.03)
    return True
