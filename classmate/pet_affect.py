"""Pure companion-affect signal layer for the desktop pet.

A3 deliverable: turns existing facts (focus finished / abandoned,
``just_right`` / ``not_understood`` feedback, answered turns, refused
actions, chat) into a mild affect signal and a gentle bubble note.

Design rules
------------
* Rejections, refusals and wrong answers are **never** punished or blamed:
  those facts map back to ``calm`` (or a gentle ``concern`` for "not yet
  understood"), never to a negative/shaming note.
* Time-to-live differs by signal, checked against an injected monotonic
  clock: ``cheer`` fades after a short burst, ``concern`` after a medium
  hold, ``focus`` follows the active focus session (no short-timer expiry,
  switched by ``focus_done`` / ``focus_abandoned``), and ``calm`` never
  decays. Expired signals fall back to ``calm`` with an empty note.
* The module is plain data + pure functions; no Qt, no controller. The
  controller calls :func:`update` at real event points and :func:`decay` on
  each periodic refresh, injecting the clock so tests stay deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Companion affect signals. ``calm`` is the neutral default.
AFFECTS: tuple[str, ...] = ("calm", "focus", "concern", "cheer")

DEFAULT_AFFECT = "calm"

#: Facts that advance the affect. Unknown facts keep the current affect.
FACT_FOCUS_STARTED = "focus_started"
FACT_FOCUS_DONE = "focus_done"
FACT_FOCUS_ABANDONED = "focus_abandoned"
FACT_FEEDBACK_JUST_RIGHT = "feedback_just_right"
FACT_FEEDBACK_NOT_UNDERSTOOD = "feedback_not_understood"
FACT_ANSWERED = "answered"
FACT_ANSWERED_ERROR = "answered_error"
FACT_REFUSED = "refused"
FACT_CHAT = "chat"

#: Mild copy per affect. ``calm`` keeps an empty note so the existing
#: bubble flow is untouched when nothing noteworthy happened.
AFFECT_NOTES: dict[str, str] = {
    "calm": "",
    "focus": "正在陪你专注，安心学。",
    "concern": "这一步没懂没关系，我们再看一遍。",
    "cheer": "搞定啦，小页为你高兴～",
}

#: Per-signal time-to-live in monotonic seconds. ``None`` means the signal
#: does not expire on a timer: ``focus`` ends when its focus session ends
#: (``focus_done`` / ``focus_abandoned``), and ``calm`` is the neutral
#: default. ``cheer`` is a short burst; ``concern`` holds for a medium
#: window but must not linger for half an hour.
TTL_SECONDS: dict[str, int | None] = {
    "calm": None,
    "focus": None,
    "concern": 600,
    "cheer": 240,
}

#: Fact → affect. Concern and cheer are forward signals; calm only resets
#: on explicit neutral facts so a transient failure does not erase a recent
#: cheer. Refusals / wrong answers fall back to calm without any blame.
_FACT_AFFECT: dict[str, str] = {
    FACT_FOCUS_STARTED: "focus",
    FACT_FOCUS_DONE: "cheer",
    FACT_FOCUS_ABANDONED: "concern",
    FACT_FEEDBACK_JUST_RIGHT: "cheer",
    FACT_FEEDBACK_NOT_UNDERSTOOD: "concern",
    FACT_ANSWERED: "cheer",
    FACT_ANSWERED_ERROR: "calm",
    FACT_REFUSED: "calm",
    FACT_CHAT: "calm",
}


@dataclass(frozen=True)
class AffectState:
    """Current affect signal plus its gentle note and stamp.

    ``since`` is the monotonic timestamp (seconds) when the signal was last
    set. ``None`` is accepted for legacy callers; an unstamped state is
    never treated as expired.
    """

    affect: str
    note: str
    since: float | None = None


def default_affect(now: float | None = None) -> AffectState:
    """Neutral default affect with an empty note."""
    return AffectState(DEFAULT_AFFECT, AFFECT_NOTES[DEFAULT_AFFECT], since=now)


def note_for(affect: str) -> str:
    """Return the gentle note for an affect, empty for unknown values."""
    return AFFECT_NOTES.get(str(affect or ""), "")


def ttl_seconds(affect: str) -> int | None:
    """Return the timer TTL for an affect; ``None`` means no expiry."""
    return TTL_SECONDS.get(str(affect or ""), None)


def _as_state(current: str | AffectState) -> AffectState:
    if isinstance(current, AffectState):
        return current
    return AffectState(str(current or DEFAULT_AFFECT), note_for(current))


def decay(state: AffectState, now: float) -> AffectState:
    """Return the state after applying expiry at injected ``now``.

    Expired signals fall back to ``calm`` with an empty note. ``focus`` and
    ``calm`` have no timer expiry, so they survive indefinitely. A state
    without a stamp is treated as not expired (legacy compatibility).
    """
    if not isinstance(state, AffectState):
        state = _as_state(state)
    ttl = ttl_seconds(state.affect)
    if ttl is None or state.since is None:
        return state
    if float(now) - float(state.since) >= ttl:
        return AffectState(DEFAULT_AFFECT, AFFECT_NOTES[DEFAULT_AFFECT], since=state.since)
    return state


def current(state: AffectState, now: float) -> AffectState:
    """Read the current affect after expiry; alias of :func:`decay`.

    The controller calls this on each refresh so the exposed affect and
    bubble note reflect what has actually expired at ``now``.
    """
    return decay(state, now)


def update(
    current: str | AffectState,
    fact: str,
    context: dict[str, Any] | None = None,
    *,
    now: float | None = None,
) -> AffectState:
    """Advance the affect from a fact.

    Unknown facts keep the current affect after expiry is applied. The
    resulting signal is stamped with ``now`` (monotonic seconds); omit it
    for legacy callers. ``context`` is reserved for future weight tuning
    (e.g. repeated misses) and currently unused.
    """
    del context
    prior = decay(_as_state(current), now if now is not None else 0.0)
    target = _FACT_AFFECT.get(str(fact or ""))
    if target is None:
        return prior
    return AffectState(target, note_for(target), since=now)
