"""Controller-level tests for the A2 state engine wiring and A3 affect payload."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from classmate import pet_affect, pet_controller
from classmate.config import Settings


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication(["pytest-state-engine"])
    yield app


def _controller(tmp_path: Path) -> pet_controller.PetController:
    settings = Settings(data_dir=tmp_path / "data")
    return pet_controller.PetController(settings, hotkey_spec="")


def test_fresh_controller_starts_idle_and_calm(tmp_path):
    controller = _controller(tmp_path)
    assert controller.pet_state == "idle"
    assert controller.affect.affect == "calm"
    assert controller.affect.note == ""


def test_event_folding_maps_to_expected_states(tmp_path):
    controller = _controller(tmp_path)
    controller._apply_event(["working"])
    assert controller.pet_state == "think"
    controller._apply_event(["success"], hold_ms=1200)
    assert controller.pet_state == "happy"
    controller._apply_event(["error"])
    assert controller.pet_state == "idle"
    controller._apply_event(["wait_user"])
    assert controller.pet_state == "listen"


def test_unknown_state_does_not_crash_and_keeps_state(tmp_path):
    controller = _controller(tmp_path)
    controller._set_state("not-a-real-state")
    assert controller.pet_state == "idle"


def test_state_token_increments_and_stale_revert_is_ignored(tmp_path):
    controller = _controller(tmp_path)
    controller._apply_event(["success"], hold_ms=1200)
    first_token = controller._state_token
    controller._apply_event(["success"], hold_ms=1200)
    assert controller._state_token == first_token + 1
    # Stale token: the old timer must not release the current happy state.
    controller._revert_state("happy", token=first_token)
    assert controller.pet_state == "happy"


def test_busy_gates_block_revert(tmp_path):
    from classmate import pet_state_table

    controller = _controller(tmp_path)
    controller._apply_event(["success"], hold_ms=1200)
    controller.busy = True
    assert not pet_state_table.should_revert_to_idle("happy", controller._flags())
    controller.busy = False
    controller.recording = True
    assert not pet_state_table.should_revert_to_idle("happy", controller._flags())


def test_dnd_and_focus_block_sleep(tmp_path):
    from classmate import pet_state_table

    controller = _controller(tmp_path)
    assert pet_state_table.can_sleep(controller.pet_state, controller._flags())
    controller.dnd = True
    assert not pet_state_table.can_sleep(controller.pet_state, controller._flags())
    controller.dnd = False
    controller.focus.start("focus")
    assert not pet_state_table.can_sleep(controller.pet_state, controller._flags())


def test_affect_facts_advance_signal(tmp_path):
    controller = _controller(tmp_path)
    controller._note_affect(pet_affect.FACT_FOCUS_DONE)
    assert controller.affect.affect == "cheer"
    controller._note_affect(pet_affect.FACT_REFUSED)
    assert controller.affect.affect == "calm"
    controller._note_affect(pet_affect.FACT_FEEDBACK_NOT_UNDERSTOOD)
    assert controller.affect.affect == "concern"


def test_state_payload_exposes_affect(tmp_path):
    controller = _controller(tmp_path)
    controller._note_affect(pet_affect.FACT_FEEDBACK_JUST_RIGHT)
    controller._write_state()
    payload = json.loads(
        (controller.settings.data_dir / "desktop_state.json").read_text(encoding="utf-8")
    )
    assert payload["affect"] == "cheer"
    assert payload["affect_note"]
    assert payload["pet_state"] == "idle"
