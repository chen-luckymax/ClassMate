"""Explicit state table for the desktop pet (Qt-free, controller-free).

D1 / A1 deliverable: the ``pet_state`` values currently scattered across
``pet_controller.py``, ``pet_window.py`` and ``pet_card.py`` are collected here
as plain data plus pure functions. This module owns:

* the state set actually observable in the current controller;
* the allowed transitions and the rejection rule for illegal ones;
* transient-state hold rules (default ≤ 2 s; existing 1200/1400/1800 ms
  values remain configurable);
* orthographic gates (``busy`` / ``recording`` / ``voice_busy`` / ``dnd`` /
  ``focus``) that block reverting to idle or falling asleep;
* event-priority folding reserved for A2 (waiting user > error > working >
  thinking > success > idle).

It deliberately imports neither ``PySide6`` nor any controller module. A2/D2
will call the decision functions here instead of re-deriving the rules inline.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

# -- State set (current controller values, see pet_controller.py) -------------

#: Stable semantic states owned by the controller.
STATES: tuple[str, ...] = ("idle", "think", "listen", "happy", "sleep")

#: Orthographic boolean flags that gate state behaviour; they are *not* pet
#: states themselves. Kept in sync with the controller fields ``busy``,
#: ``recording``, ``voice_busy``, ``dnd`` and ``focus.active()``.
ORTHOGRAPHIC_FLAGS: tuple[str, ...] = (
    "busy",
    "recording",
    "voice_busy",
    "dnd",
    "focus",
)

#: Transient states finish after a hold and revert to ``idle`` unless an
#: orthographic gate still holds the current session.
TRANSIENT_STATES: frozenset[str] = frozenset({"happy"})

#: Session states are held by an explicit business turn and never revert on a
#: timer: ``think`` / ``listen`` end when their request resolves, ``sleep``
#: wakes on ``touch()``.
SESSION_STATES: frozenset[str] = frozenset({"think", "listen", "sleep"})

#: Default transient hold target: the A1 acceptance budget is ≤ 2 s.
DEFAULT_HOLD_MS = 1400

#: Per-state default hold. Existing call sites pass 1200 / 1400 / 1800 ms;
#: the explicit caller value still wins, so no legacy timing has to move here.
PRESET_HOLD_MS: dict[str, int] = {"happy": 1400}

# -- Transition table ---------------------------------------------------------

#: Allowed transitions. The set reflects paths actually reachable today;
#: reserved entries are marked in the D1/A1 design doc. A rejected transition
#: is reported back instead of mutating state.
TRANSITIONS: dict[str, frozenset[str]] = {
    "idle": frozenset({"idle", "think", "listen", "happy", "sleep"}),
    "think": frozenset({"idle", "think", "listen", "happy"}),
    "listen": frozenset({"idle", "think", "listen", "happy"}),
    "happy": frozenset({"idle", "think", "listen", "happy"}),
    "sleep": frozenset({"idle", "think", "listen", "sleep", "happy"}),
}

# -- Event priority folding (A2 reserved, usable now) -------------------------

#: Priority rank for A2 event folding: waiting user > error > working >
#: thinking > success > idle. Higher number wins.
EVENT_PRIORITY: dict[str, int] = {
    "wait_user": 5,
    "error": 4,
    "working": 3,
    "thinking": 2,
    "success": 1,
    "idle": 0,
}

#: Event → suggested state. ``error`` currently maps to ``idle`` because the
#: controller ends failed turns on idle; a dedicated error state is a future
#: extension point.
EVENT_STATE: dict[str, str] = {
    "wait_user": "listen",
    "error": "idle",
    "working": "think",
    "thinking": "think",
    "success": "happy",
    "idle": "idle",
}

#: Mirrors ``pet_animations.CONTROLLER_ACTION_MAP`` so future state consumers
#: have one canonical mapping to align against instead of a third copy.
CONTROLLER_STATE_ACTION_MAP: dict[str, str] = {
    "idle": "idle",
    "think": "think",
    "listen": "listen",
    "happy": "happy",
    "sleep": "sleep",
}


# -- Decision result ----------------------------------------------------------


@dataclass(frozen=True)
class TransitionResult:
    """Outcome of an attempted state entry."""

    accepted: bool
    state: str
    reason: str


# -- Context helpers ----------------------------------------------------------


def make_flags(
    *,
    busy: bool = False,
    recording: bool = False,
    voice_busy: bool = False,
    dnd: bool = False,
    focus: bool = False,
) -> dict[str, bool]:
    """Build an orthographic flag dict with the current defaults filled in."""
    return {
        "busy": bool(busy),
        "recording": bool(recording),
        "voice_busy": bool(voice_busy),
        "dnd": bool(dnd),
        "focus": bool(focus),
    }


def _flag(flags: Mapping[str, Any] | None, name: str) -> bool:
    return bool((flags or {}).get(name, False))


# -- State queries ------------------------------------------------------------


def known_state(state: str) -> bool:
    """Return True when ``state`` is part of the registered state set."""
    return str(state or "") in STATES


def allowed_states(state: str) -> tuple[str, ...]:
    """Return the states ``state`` may transition to (empty if unknown)."""
    if not known_state(state):
        return ()
    return tuple(sorted(TRANSITIONS[str(state)]))


def can_transition(current: str, target: str) -> bool:
    """Return True when ``current`` → ``target`` is an allowed transition."""
    if not known_state(current) or not known_state(target):
        return False
    return target in TRANSITIONS[str(current)]


def next_state(current: str, target: str) -> str | None:
    """Return ``target`` when allowed, otherwise ``None``."""
    return target if can_transition(current, target) else None


def enter_state(
    current: str,
    target: str,
    *,
    flags: Mapping[str, Any] | None = None,
) -> TransitionResult:
    """Attempt a transition from ``current`` to ``target``.

    Unknown states and transitions outside the table are rejected without
    side effects. The ``flags`` mapping gates sleeping: entering ``sleep``
    requires :func:`can_sleep` to pass (idle, and not busy / recording /
    voice-busy / DND / in an active focus session). ``flags`` is ``None``
    or empty-compatible; transition legality itself otherwise does not
    depend on it.
    """
    if not known_state(target):
        return TransitionResult(False, str(current or ""), f"unknown state {target!r}")
    if not known_state(current):
        return TransitionResult(False, str(target or ""), f"unknown current state {current!r}")
    if target == "sleep" and not can_sleep(current, flags):
        return TransitionResult(
            False,
            str(current),
            f"cannot fall asleep from {current!r} under current flags",
        )
    if not can_transition(current, target):
        return TransitionResult(False, str(current), f"illegal transition {current!r} → {target!r}")
    return TransitionResult(True, str(target), "allowed")


# -- Classification / hold rules ---------------------------------------------


def is_transient(state: str) -> bool:
    """Return True when ``state`` finishes after its hold and reverts."""
    return str(state or "") in TRANSIENT_STATES


def default_hold_ms(state: str) -> int:
    """Default hold for a state; non-transient states hold for 0 ms."""
    if not is_transient(state):
        return 0
    return PRESET_HOLD_MS.get(str(state), DEFAULT_HOLD_MS)


def hold_expired(now: float, started_at: float, hold_ms: int) -> bool:
    """Pure clock check: has the hold elapsed (monotonic seconds injected)."""
    return float(now) - float(started_at) >= (float(hold_ms) / 1000.0)


def can_sleep(state: str, flags: Mapping[str, Any] | None) -> bool:
    """Return True when the pet may fall asleep from the given state.

    Mirrors ``_maybe_rest``: only from idle, and suppressed while busy,
    recording, voice-busy, in DND, or inside an active focus session.
    """
    if str(state or "") != "idle":
        return False
    if _flag(flags, "busy") or _flag(flags, "recording") or _flag(flags, "voice_busy"):
        return False
    if _flag(flags, "dnd") or _flag(flags, "focus"):
        return False
    return True


def should_revert_to_idle(state: str, flags: Mapping[str, Any] | None) -> bool:
    """Return True when a transient hold may release back to idle.

    Mirrors ``_revert_state``: a busy / recording / voice-busy session keeps
    the current state; the timer only releases when nothing holds it.
    """
    if not is_transient(state):
        return False
    if _flag(flags, "busy") or _flag(flags, "recording") or _flag(flags, "voice_busy"):
        return False
    return True


# -- Event folding (A2) -------------------------------------------------------


def state_for_event(event: str) -> str:
    """Map an event to its suggested state; unknown events fall back to idle."""
    return EVENT_STATE.get(str(event or ""), "idle")


def resolve_event_priority(event: str) -> int:
    """Priority rank of an event; unknown events rank lowest."""
    return EVENT_PRIORITY.get(str(event or ""), -1)


def resolve_highest_priority_state(
    events: list[str] | tuple[str, ...],
    *,
    flags: Mapping[str, Any] | None = None,
) -> str:
    """Fold several events into one state using the A2 priority order.

    The highest-priority event wins; ties keep the first listed event.
    ``flags`` is accepted for future gating (e.g. a working session cannot be
    suppressed by a success event) and currently does not change the result.
    """
    del flags
    best_event = "idle"
    best_rank = resolve_event_priority(best_event)
    for event in events or ():
        rank = resolve_event_priority(event)
        if rank > best_rank:
            best_event = event
            best_rank = rank
    return state_for_event(best_event)
