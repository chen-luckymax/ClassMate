"""Per-call focus duration: timer override, controller wiring, honest refusal.

Covers the 1–180 minute range end to end: ``describe_action`` parses minutes,
``pending_action`` carries them, ``confirm_action`` starts the timer with the
requested duration, and out-of-range / unsupported durations are refused
instead of silently starting a 25-minute session.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate.config import Settings
from classmate.pet_controller import PetController
from classmate.pet_focus import FocusTimer


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-focus-duration"])
    yield app


def _make_run(settings: Settings, run_id: str, title: str) -> None:
    folder = settings.data_dir / "videos" / run_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "timeline.json").write_text(
        json.dumps({"title": title, "source_url": ""}, ensure_ascii=False),
        encoding="utf-8",
    )
    (folder / "run.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
    (folder / "note.md").write_text("# 笔记\n结构体是自定义类型。\n", encoding="utf-8")


def _controller(tmp_path: Path, run_id: str = "demo", title: str = "结构体") -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    _make_run(settings, run_id, title)
    controller = PetController(settings, hotkey_spec="")
    controller.select_manual(
        {"run_id": run_id, "title": title, "work_dir": str(settings.data_dir / "videos" / run_id)}
    )
    return controller


def _fresh_controller(tmp_path: Path) -> PetController:
    settings = Settings(data_dir=tmp_path / "data")
    return PetController(settings, hotkey_spec="")


# --------------------------------------------------------------------------- #
# FocusTimer: per-call duration override
# --------------------------------------------------------------------------- #


def test_timer_start_accepts_per_call_duration() -> None:
    timer = FocusTimer(focus_seconds=25 * 60)
    timer.start("focus", now=100.0, duration_seconds=45 * 60)
    assert timer.active()
    assert timer.duration == 45 * 60
    assert timer.remaining(now=100.0) == 45 * 60
    assert "45:00" in timer.status_text(now=100.0)

    # A second session without an override falls back to the configured default.
    timer.stop()
    timer.start("focus", now=200.0)
    assert timer.duration == 25 * 60


def test_timer_duration_floored_at_one_second() -> None:
    timer = FocusTimer()
    timer.start("focus", now=0.0, duration_seconds=0)
    assert timer.duration == 1
    timer.stop()
    timer.start("focus", now=0.0, duration_seconds=-12)
    assert timer.duration == 1


# --------------------------------------------------------------------------- #
# Controller: start_focus honours minutes
# --------------------------------------------------------------------------- #


def test_controller_start_focus_uses_requested_minutes(qapp, tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    controller.start_focus("focus", minutes=45)
    assert controller.focus.active()
    assert controller.focus.duration == 45 * 60
    assert "45" in controller.status

    controller.stop_focus()
    controller.start_focus("focus")
    # No requested minutes keeps the 25-minute default.
    assert controller.focus.duration == 25 * 60


@pytest.mark.parametrize("minutes", (0, -5, 181, 300))
def test_controller_start_focus_rejects_out_of_range(qapp, tmp_path: Path, minutes: int) -> None:
    controller = _controller(tmp_path)
    controller.start_focus("focus", minutes=minutes)
    assert not controller.focus.active()
    assert "1–180" in controller.status


# --------------------------------------------------------------------------- #
# Ask -> pending_action -> confirm flow carries minutes
# --------------------------------------------------------------------------- #


def test_action_flow_starts_requested_minutes(qapp, tmp_path: Path) -> None:
    controller = _controller(tmp_path)

    assert controller.ask("开始专注 45 分钟") is True
    assert controller.pending_action is not None
    assert controller.pending_action["kind"] == "start_focus"
    assert controller.pending_action["minutes"] == 45
    assert not controller.focus.active()

    assert controller.confirm_action() is True
    assert controller.focus.active()
    assert controller.focus.duration == 45 * 60
    assert controller.pending_action is None
    assert "45" in controller.status


def test_out_of_range_action_is_refused_without_pending(qapp, tmp_path: Path) -> None:
    controller = _controller(tmp_path)

    assert controller.ask("开始专注 200 分钟") is True
    # Refused duration must not queue a confirmable action or start a timer.
    assert controller.pending_action is None
    assert not controller.focus.active()
    last = controller.current_chat()[-1]
    assert "1–180" in last["content"]
    assert last["source"] == "当前状态"


def test_bare_start_keeps_default_minutes(qapp, tmp_path: Path) -> None:
    controller = _controller(tmp_path)
    assert controller.ask("开始专注") is True
    assert controller.pending_action["minutes"] == 25
    controller.confirm_action()
    assert controller.focus.duration == 25 * 60


# --------------------------------------------------------------------------- #
# No-run regression: meta answers a nudge; action/chat are intercepted
# --------------------------------------------------------------------------- #


def test_meta_answers_without_a_run(qapp, tmp_path: Path) -> None:
    controller = _fresh_controller(tmp_path)
    answers: list[dict[str, object]] = []
    controller.answerReady.connect(answers.append)

    assert controller.ask("我在看啥") is True
    assert answers, "meta handler should still emit an answer without a run"
    assert "还没收到" in str(answers[-1]["answer"])
    assert "网页" in str(answers[-1]["answer"])
    # The no-run answer is stored under the empty chat key, not the active run.
    assert controller.conversations.get("")


def test_action_and_chat_intercepted_without_run(qapp, tmp_path: Path) -> None:
    controller = _fresh_controller(tmp_path)

    assert controller.ask("开始专注 25 分钟") is False
    assert controller.pending_action is None
    assert "打开网页" in controller.status
    assert not controller.focus.active()

    assert controller.ask("你好") is False
    assert controller.pending_action is None
    assert "打开网页" in controller.status

# --------------------------------------------------------------------------- #
# Desktop menu: presets + custom dialog use the same start_focus(minutes=...)
# --------------------------------------------------------------------------- #


def test_pet_menu_presets_and_custom_start_requested_duration(qapp, tmp_path: Path, monkeypatch) -> None:
    from PySide6.QtWidgets import QInputDialog, QMenu

    from classmate.pet_app import FOCUS_PRESET_MINUTES, PetApp

    settings = Settings(data_dir=tmp_path / "data")
    app = PetApp(settings, hotkey_spec="", hidden=True)
    try:
        menu = QMenu()
        app._populate_focus_menu(menu)
        acts = {a.text(): a for a in menu.actions() if not a.isSeparator() and a.menu() is None}
        for preset in FOCUS_PRESET_MINUTES:
            assert f"🍅 开始专注 {preset} 分钟" in acts
        assert "✏️ 自定义专注时长…" in acts

        acts["🍅 开始专注 45 分钟"].trigger()
        qapp.processEvents()
        assert app.controller.focus.active()
        assert app.controller.focus.duration == 45 * 60
        assert app._focus_planned == 45 * 60
        app.controller.tick_focus(now=app.controller.focus.ends_at + 0.2)
        qapp.processEvents()
        events = json.loads((settings.data_dir / "pet_focus_log.json").read_text(encoding="utf-8"))["events"]
        assert events[-1]["completed"] is True and events[-1]["minutes"] == 45.0

        monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (37, True))
        acts["✏️ 自定义专注时长…"].trigger()
        qapp.processEvents()
        assert app.controller.focus.active() and app.controller.focus.duration == 37 * 60
        assert app._focus_planned == 37 * 60
        app._stop_focus()
        qapp.processEvents()
        assert not app.controller.focus.active()

        monkeypatch.setattr(QInputDialog, "getInt", lambda *args, **kwargs: (50, False))
        acts["✏️ 自定义专注时长…"].trigger()
        qapp.processEvents()
        assert not app.controller.focus.active(), "cancelled dialog must not start a timer"

        main_menu = app._build_pet_menu()
        focus_entry = next(a for a in main_menu.actions() if a.text() == "⏱️ 专注陪伴" and a.menu())
        labels = {a.text() for a in focus_entry.menu().actions()}
        assert "🍅 开始专注 15 分钟" in labels and "🍅 开始专注 60 分钟" in labels
    finally:
        app.shutdown()

