"""Pure tests for the pet repaint-pacing policy."""

from __future__ import annotations

from classmate import pet_tempo


def test_should_run_timer_only_for_visible_motion_enabled_pet() -> None:
    assert pet_tempo.should_run_timer(visible=True, reduced_motion=False) is True
    assert pet_tempo.should_run_timer(visible=False, reduced_motion=False) is False
    assert pet_tempo.should_run_timer(visible=True, reduced_motion=True) is False


def test_timer_interval_idle_active_and_reduced_motion() -> None:
    assert pet_tempo.timer_interval_ms() == pet_tempo.IDLE_INTERVAL_MS
    assert pet_tempo.timer_interval_ms(hover=True) == pet_tempo.ACTIVE_INTERVAL_MS
    assert pet_tempo.timer_interval_ms(active_action=True) == pet_tempo.ACTIVE_INTERVAL_MS
    assert pet_tempo.timer_interval_ms(dragging=True) == pet_tempo.ACTIVE_INTERVAL_MS
    assert pet_tempo.timer_interval_ms(throwing=True) == pet_tempo.ACTIVE_INTERVAL_MS
    assert pet_tempo.timer_interval_ms(reduced_motion=True, hover=True, active_action=True) == 0
    assert pet_tempo.ACTIVE_INTERVAL_MS < pet_tempo.IDLE_INTERVAL_MS