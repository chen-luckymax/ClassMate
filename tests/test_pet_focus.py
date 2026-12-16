"""Pure tests for the focus timer and desktop-controller integration."""

from __future__ import annotations

import pytest

from classmate.pet_focus import FocusTimer, format_clock


def test_focus_timer_counts_down_on_monotonic_deadline() -> None:
    timer = FocusTimer(focus_seconds=25 * 60, break_seconds=5 * 60)
    assert not timer.active()
    assert timer.status_text(now=100.0) == ""
    timer.start("focus", now=100.0)
    assert timer.active() and timer.kind == "focus"
    assert timer.remaining(now=100.0) == 1500
    assert timer.status_text(now=100.0) == "🍅 专注中 25:00"
    assert timer.remaining(now=100.0 + 1499.2) == 1
    assert timer.status_text(now=100.0 + 60.0) == "🍅 专注中 24:00"
    assert timer.tick(now=100.0 + 1499.9) == ""
    assert timer.active()


def test_focus_timer_finishes_once_and_counts_rounds() -> None:
    timer = FocusTimer(focus_seconds=3, break_seconds=2)
    timer.start("focus", now=10.0)
    assert timer.tick(now=13.0) == "focus"
    assert not timer.active()
    assert timer.tick(now=14.0) == ""
    assert timer.rounds_completed == 1
    timer.start("break", now=20.0)
    assert timer.status_text(now=20.0) == "☕ 休息中 00:02"
    assert timer.tick(now=22.0) == "break"
    assert timer.rounds_completed == 1
    assert timer.remaining(now=30.0) == 0


def test_focus_timer_stop_snapshot_and_format() -> None:
    timer = FocusTimer(focus_seconds=60, break_seconds=30)
    timer.start("focus", now=5.0)
    snap = timer.snapshot(now=15.0)
    assert snap == {
        "active": True,
        "kind": "focus",
        "duration": 60,
        "remaining": 50,
        "text": "🍅 专注中 00:50",
        "rounds_completed": 0,
    }
    timer.stop()
    assert not timer.active()
    assert timer.snapshot(now=15.0)["active"] is False
    assert format_clock(0) == "00:00"
    assert format_clock(65) == "01:05"
    assert format_clock(-5) == "00:00"
    with pytest.raises(ValueError):
        timer.start("nap")


def test_focus_timer_is_not_persisted_across_restart() -> None:
    first = FocusTimer(focus_seconds=60)
    first.start("focus", now=0.0)
    first.rounds_completed = 2
    # A fresh instance is what a restarted app gets: no half-finished countdown.
    second = FocusTimer(focus_seconds=60)
    assert not second.active()
    assert second.rounds_completed == 0


def test_timer_defaults_are_25_and_5_minutes() -> None:
    timer = FocusTimer()
    assert timer.focus_seconds == 25 * 60
    assert timer.break_seconds == 5 * 60