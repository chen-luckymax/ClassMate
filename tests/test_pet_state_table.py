"""Pure tests for the A1 pet state table (no Qt needed)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import classmate.pet_state_table as state_table
from classmate.pet_state_table import (
    ORTHOGRAPHIC_FLAGS,
    STATES,
    SESSION_STATES,
    TRANSITIONS,
    can_sleep,
    can_transition,
    default_hold_ms,
    enter_state,
    hold_expired,
    is_transient,
    known_state,
    make_flags,
    next_state,
    resolve_highest_priority_state,
    resolve_event_priority,
    should_revert_to_idle,
    state_for_event,
)

_MODULE_PATH = Path(state_table.__file__)


# -- state set ----------------------------------------------------------------


def test_states_match_current_controller_values():
    assert STATES == ("idle", "think", "listen", "happy", "sleep")
    for state in STATES:
        assert known_state(state)
    assert not known_state("")
    assert not known_state("confused")


def test_orthographic_flags_cover_current_controller_fields():
    assert set(ORTHOGRAPHIC_FLAGS) == {
        "busy",
        "recording",
        "voice_busy",
        "dnd",
        "focus",
    }


def test_idle_enters_session_and_transient_states():
    for target in ("think", "listen", "happy", "sleep"):
        assert can_transition("idle", target)
        assert next_state("idle", target) == target


def test_self_transition_is_allowed():
    for state in STATES:
        assert can_transition(state, state)


def test_illegal_transition_is_rejected():
    assert not can_transition("happy", "sleep")
    assert next_state("happy", "sleep") is None
    result = enter_state("happy", "sleep")
    assert not result.accepted
    assert result.state == "happy"


def test_sleep_to_happy_is_allowed():
    assert can_transition("sleep", "happy")
    result = enter_state("sleep", "happy")
    assert result.accepted
    assert result.state == "happy"


def test_enter_state_flags_gate_sleep():
    assert enter_state("idle", "sleep", flags=make_flags()).accepted
    for flag in ("busy", "recording", "voice_busy", "dnd", "focus"):
        rejected = enter_state("idle", "sleep", flags=make_flags(**{flag: True}))
        assert not rejected.accepted
        assert rejected.state == "idle"
    # Non-idle cannot sleep even with all flags clear.
    assert not enter_state("happy", "sleep", flags=make_flags()).accepted


def test_unknown_state_is_rejected():
    assert not known_state("napping")
    assert not can_transition("idle", "napping")
    rejected = enter_state("idle", "napping")
    assert not rejected.accepted
    rejected_current = enter_state("napping", "idle")
    assert not rejected_current.accepted


# -- classification / hold ----------------------------------------------------


def test_happy_is_transient_with_hold_under_two_seconds():
    assert is_transient("happy")
    assert default_hold_ms("happy") <= 2000
    for state in ("idle", "think", "listen", "sleep"):
        assert not is_transient(state)
        assert default_hold_ms(state) == 0


def test_session_states_are_not_transient():
    assert SESSION_STATES == frozenset({"think", "listen", "sleep"})
    assert "happy" not in SESSION_STATES


def test_hold_expired_clock_is_pure():
    assert not hold_expired(now=1.0, started_at=0.0, hold_ms=1400)
    assert hold_expired(now=1.5, started_at=0.0, hold_ms=1400)
    assert hold_expired(now=1.4, started_at=0.0, hold_ms=1400)


def test_revert_to_idle_when_no_gate_holds():
    flags = make_flags()
    assert should_revert_to_idle("happy", flags)
    assert not should_revert_to_idle("think", flags)


def test_busy_recording_voice_busy_block_revert():
    for flag in ("busy", "recording", "voice_busy"):
        flags = make_flags(**{flag: True})
        assert not should_revert_to_idle("happy", flags)


def test_dnd_and_focus_block_sleep():
    assert can_sleep("idle", make_flags())
    assert not can_sleep("idle", make_flags(dnd=True))
    assert not can_sleep("idle", make_flags(focus=True))


def test_can_sleep_requires_idle():
    for state in ("think", "listen", "happy", "sleep"):
        assert not can_sleep(state, make_flags())


def test_sleep_wakes_to_idle():
    assert can_transition("sleep", "idle")
    result = enter_state("sleep", "idle")
    assert result.accepted


# -- event priority folding (A2) ---------------------------------------------


def test_error_overrides_thinking():
    assert resolve_highest_priority_state(["thinking", "error"]) == "idle"
    assert state_for_event("error") == "idle"


def test_wait_user_is_highest_priority():
    priority = resolve_event_priority("wait_user")
    for event in ("error", "working", "thinking", "success", "idle"):
        assert priority > resolve_event_priority(event)
    assert resolve_highest_priority_state(["wait_user", "error", "success"]) == "listen"


def test_success_does_not_override_working():
    assert resolve_highest_priority_state(["working", "success"]) == "think"
    assert resolve_highest_priority_state(["thinking", "success"]) == "think"


def test_event_priority_order_matches_a2_spec():
    order = ["wait_user", "error", "working", "thinking", "success", "idle"]
    ranks = [resolve_event_priority(event) for event in order]
    assert ranks == sorted(ranks, reverse=True)


# -- dependency hygiene -------------------------------------------------------


def test_module_has_no_qt_or_controller_imports():
    tree = ast.parse(_MODULE_PATH.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
    for module in imported:
        assert not module.startswith("PySide6"), module
        assert not module.startswith("Qt"), module
        assert not module.startswith("classmate.pet_controller"), module
    check = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import classmate.pet_state_table; assert 'PySide6' not in sys.modules",
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert check.returncode == 0, check.stderr


def test_controller_action_map_aligns_with_states():
    for state in STATES:
        assert state_table.CONTROLLER_STATE_ACTION_MAP[state] == state
    assert set(state_table.CONTROLLER_STATE_ACTION_MAP) == set(STATES)


def test_transition_table_covers_every_known_state():
    assert set(TRANSITIONS) == set(STATES)
    for state, targets in TRANSITIONS.items():
        assert targets <= set(STATES)
