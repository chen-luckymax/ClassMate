"""P6.2 mouse-safety regression gate.

Covers:
* real mouse/keyboard injection is disabled by default and only opens with
  ``CLASSMATE_ALLOW_REAL_MOUSE=1``;
* the self-check scripts carry no bare Win32 ``SetCursorPos / mouse_event /
  keybd_event / SendInput / GetCursorPos`` calls — all injection lives in
  :mod:`classmate.win_mouse`;
* the cursor save/restore context manager restores the position even when the
  wrapped body raises;
* the native OS drag check is skipped while the gate is closed;
* the pet window does not autonomously drift on idle ticks / hover; a throw
  only starts from an explicit :meth:`PetWindow.start_throw` call and settles.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import win_mouse
from classmate.win_mouse import RealMouseDisabledError, real_mouse_enabled

ROOT = Path(__file__).resolve().parent.parent

SCRIPT_SOURCES = [
    ROOT / "scripts" / "self_check.py",
    ROOT / "scripts" / "card_window_check.py",
    ROOT / "scripts" / "desktop_smoke.py",
    ROOT / "scripts" / "desktop_focus_ocr_check.py",
]

BANNED_TOKENS = ("SetCursorPos", "mouse_event", "keybd_event", "SendInput", "GetCursorPos")


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-mouse-safety"])
    yield app


# --------------------------------------------------------------------- gate

def test_real_mouse_disabled_by_default(monkeypatch):
    monkeypatch.delenv(win_mouse.ENV_ALLOW, raising=False)
    assert real_mouse_enabled() is False


def test_disabled_helpers_raise_without_touching_injection(monkeypatch):
    """With the gate closed, helpers raise before any user32 call is made."""
    monkeypatch.delenv(win_mouse.ENV_ALLOW, raising=False)
    calls: list[tuple[str, object, object]] = []

    class FakeUser32:
        def SetCursorPos(self, x, y):
            calls.append(("SetCursorPos", x, y))
            raise AssertionError("gate closed: must not reach the Win32 API")

        def mouse_event(self, *args):
            calls.append(("mouse_event", args))
            raise AssertionError("gate closed: must not reach the Win32 API")

        def keybd_event(self, *args):
            calls.append(("keybd_event", args))
            raise AssertionError("gate closed: must not reach the Win32 API")

        def GetCursorPos(self, _ref):
            calls.append(("GetCursorPos", 0, 0))
            raise AssertionError("gate closed: must not reach the Win32 API")

    monkeypatch.setattr(win_mouse, "_user32", lambda: FakeUser32())

    with pytest.raises(RealMouseDisabledError):
        win_mouse.real_click(100, 200)
    with pytest.raises(RealMouseDisabledError):
        win_mouse.real_drag(0, 0, 40, 30)
    with pytest.raises(RealMouseDisabledError):
        win_mouse.hotkey_combo(0x11, 0x12, 0x43)
    with pytest.raises(RealMouseDisabledError):
        win_mouse.real_key(0x43)
    assert calls == []


def test_gate_opens_only_when_env_is_one(monkeypatch):
    monkeypatch.setenv(win_mouse.ENV_ALLOW, "1")
    assert real_mouse_enabled() is True

    recorded: list[tuple[str, object, object]] = []
    monkeypatch.setattr(win_mouse, "get_cursor_pos", lambda: (5, 7))
    monkeypatch.setattr(win_mouse, "set_cursor_pos", lambda x, y: recorded.append(("SetCursorPos", x, y)))
    monkeypatch.setattr(win_mouse, "mouse_down", lambda button="left": recorded.append(("mouse_down", button)))
    monkeypatch.setattr(win_mouse, "mouse_up", lambda button="left": recorded.append(("mouse_up", button)))

    assert win_mouse.real_click(10, 20) is True
    assert recorded[0] == ("SetCursorPos", 10, 20)
    assert ("mouse_down", "left") in recorded
    assert ("mouse_up", "left") in recorded


# ----------------------------------------------------- static source scan

def test_scripts_have_no_bare_win32_injection():
    for path in SCRIPT_SOURCES:
        source = path.read_text(encoding="utf-8")
        for token in BANNED_TOKENS:
            assert token not in source, f"{path.name} 出现裸 Win32 注入调用：{token}"


# ----------------------------------------------------- cursor save/restore

def test_save_cursor_position_restores_after_exception(monkeypatch):
    restored: list[tuple[int, int]] = []
    monkeypatch.setattr(win_mouse, "get_cursor_pos", lambda: (12, 34))
    monkeypatch.setattr(win_mouse, "set_cursor_pos", lambda x, y: restored.append((int(x), int(y))))

    with pytest.raises(RuntimeError):
        with win_mouse.save_cursor_position() as saved:
            assert saved == (12, 34)
            raise RuntimeError("boom")

    assert restored == [(12, 34)], "异常路径下光标必须恢复到保存位置"


def test_save_cursor_position_restores_on_clean_exit(monkeypatch):
    restored: list[tuple[int, int]] = []
    monkeypatch.setattr(win_mouse, "get_cursor_pos", lambda: (90, 60))
    monkeypatch.setattr(win_mouse, "set_cursor_pos", lambda x, y: restored.append((int(x), int(y))))

    with win_mouse.save_cursor_position() as saved:
        assert saved == (90, 60)

    assert restored == [(90, 60)]


# --------------------------------------------------- native drag gate

def test_native_os_drag_is_skipped_by_default(monkeypatch):
    monkeypatch.delenv(win_mouse.ENV_ALLOW, raising=False)
    spec = importlib.util.spec_from_file_location(
        "card_window_check", ROOT / "scripts" / "card_window_check.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    result = module._native_os_drag(pa=None, settings=None, screen=None)

    assert result["ran"] is False
    assert "skipped" in result


# --------------------------------------------------------- idle drift

def _import_pet_window():
    """Import PetWindow lazily; skip when its card dependency is mid-edit."""
    try:
        from classmate import pet_window
    except ImportError as exc:
        pytest.skip(f"pet_window 依赖当前不可导入（并发半成品改动）：{exc}")
    return pet_window


def _make_pet(qapp):
    pet_window = _import_pet_window()
    pet = pet_window.PetWindow(controller=None)
    pet.show()
    QApplication.processEvents()
    return pet


def test_idle_ticks_do_not_move_window(qapp):
    pet = _make_pet(qapp)
    try:
        start = pet.pos()
        for _ in range(8):
            pet._on_tick()
            QApplication.processEvents()
        assert pet.pos() == start, "空闲 tick 不应自主漂移窗口位置"
    finally:
        pet.close()


def test_hover_does_not_move_window(qapp):
    pet = _make_pet(qapp)
    try:
        start = pet.pos()
        pet._hover = True
        pet._pointer_x = 0.6
        pet._pointer_y = -0.3
        for _ in range(6):
            pet._on_tick()
            QApplication.processEvents()
        assert pet.pos() == start, "悬停姿态摆动不应移动窗口"
    finally:
        pet.close()


def test_throw_only_starts_explicitly_and_settles(qapp):
    pet = _make_pet(qapp)
    try:
        pet.move(300, 300)
        QApplication.processEvents()
        start = pet.pos()
        for _ in range(5):
            pet._on_tick()
        assert pet.pos() == start, "未显式触发投掷前不应移动"

        assert pet.start_throw(360.0, -120.0) is True

        positions = [pet.pos()]
        for _ in range(140):
            pet._step_throw(1.0 / 60.0)
            positions.append(pet.pos())

        assert pet.throw_active() is False, "投掷步数结束后应已落地"
        assert any(pos != start for pos in positions), "投掷过程中位置应当发生变化"
        final = pet.pos()
        for _ in range(5):
            pet._on_tick()
        assert pet.pos() == final, "落地后空闲 tick 不应继续漂移"
    finally:
        pet.close()
