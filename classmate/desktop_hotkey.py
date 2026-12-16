"""Windows global hotkey helper shared by the Tk and Qt desktop companions."""

from __future__ import annotations

import ctypes
import os
import re
import threading

try:  # Windows-only; the module stays importable elsewhere.
    from ctypes import wintypes
except ImportError:  # pragma: no cover - non-Windows
    wintypes = None  # type: ignore[assignment]

HOTKEY_ID = 0xCA11
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000


def parse_hotkey(spec: str) -> tuple[int, int]:
    """Return (modifiers, virtual-key) for ``ctrl+alt+c`` style strings."""
    mods = 0
    vk: int | None = None
    parts = [part.strip().lower() for part in (spec or "").replace(" ", "").split("+") if part.strip()]
    if not parts:
        raise ValueError("热键不能为空")
    for part in parts:
        if part in {"ctrl", "control"}:
            mods |= MOD_CONTROL
        elif part in {"alt"}:
            mods |= MOD_ALT
        elif part in {"shift"}:
            mods |= MOD_SHIFT
        elif part in {"win", "windows", "meta"}:
            mods |= MOD_WIN
        elif len(part) == 1 and part.isalpha():
            vk = ord(part.upper())
        elif len(part) == 1 and part.isdigit():
            vk = ord(part)
        elif re.fullmatch(r"f(?:[1-9]|1[0-9]|2[0-4])", part):
            vk = 0x70 + int(part[1:]) - 1
        else:
            raise ValueError(f"不认识的键：{part}")
    if not mods or vk is None:
        raise ValueError("热键至少要有一个修饰键和一个主键，例如 ctrl+alt+c")
    return mods, vk


class HotkeyListener(threading.Thread):
    """RegisterHotKey on its own message loop. Daemon: process exit cleans up."""

    def __init__(self, callback, spec: str = "ctrl+alt+c") -> None:
        super().__init__(name="classmate-hotkey", daemon=True)
        self.callback = callback
        self.spec = spec
        self.modifiers, self.vk = parse_hotkey(spec)
        self.error = ""

    def run(self) -> None:
        if os.name != "nt":
            self.error = "全局热键只支持 Windows"
            return
        user32 = ctypes.windll.user32
        user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.RegisterHotKey.restype = ctypes.c_int
        if not user32.RegisterHotKey(None, HOTKEY_ID, self.modifiers | MOD_NOREPEAT, self.vk):
            self.error = f"热键 {self.spec} 注册失败（可能被其他程序占用）"
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)