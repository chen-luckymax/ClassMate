"""Pure start / loop / end phase split and ease envelope for pet actions.

A4 deliverable: selected actions with clear start and end beats (jump,
wave, eat) are divided into a start ramp, a holding loop and an end ramp.
The phase and its envelope are plain functions of explicit time; the render
layer keeps its existing pose/keyframe selection and only consults these
windows for the cross-fade ease. No frames are added and the 17 poses /
21 actions asset contract is unchanged.

Reduced-motion pets keep the original static path; this module does not
drive that path itself.
"""

from __future__ import annotations

from .pet_animations import POSE_FADE_SECONDS

PHASE_START = "start"
PHASE_LOOP = "loop"
PHASE_END = "end"

#: Actions with an explicit start beat and a settled end beat.
PHASED_ACTIONS: frozenset[str] = frozenset({"jump", "wave", "eat"})


def supports_phases(key: str) -> bool:
    """Whether the action carries explicit start/loop/end phases."""
    return str(key or "") in PHASED_ACTIONS


def _fade_span(duration: float, fade_seconds: float | None) -> float:
    duration = max(0.0, float(duration))
    fade = POSE_FADE_SECONDS if fade_seconds is None else max(0.0, float(fade_seconds))
    if duration <= 0.0:
        return 0.0
    return min(fade, duration / 2.0)


def phase_boundaries(duration: float, fade_seconds: float | None = None) -> dict[str, float]:
    """Return start/loop/end boundaries in seconds for a given action length."""
    fade = _fade_span(duration, fade_seconds)
    length = max(0.0, float(duration))
    loop_at = fade
    end_at = length - fade
    return {"start": 0.0, "loop": loop_at, "end": end_at, "duration": length, "fade": fade}


def phase_at(key: str, t: float, duration: float) -> str:
    """Phase of ``key`` at explicit time ``t`` (seconds from action start)."""
    if not supports_phases(key) or duration <= 0.0:
        return PHASE_LOOP
    boundaries = phase_boundaries(duration)
    clock = min(max(0.0, float(t)), boundaries["duration"])
    if clock < boundaries["loop"]:
        return PHASE_START
    if clock >= boundaries["end"]:
        return PHASE_END
    return PHASE_LOOP


def envelope(phase: str, t: float, duration: float, fade_seconds: float | None = None) -> float:
    """Ease weight in [0, 1] for a phase.

    * start: ramps 0 → 1
    * loop: holds 1
    * end: ramps 1 → 0
    The result is clamped to [0, 1]; unknown phases hold 1.
    """
    boundaries = phase_boundaries(duration, fade_seconds)
    clock = min(max(0.0, float(t)), boundaries["duration"])
    fade = boundaries["fade"]
    if phase == PHASE_START and fade > 0.0:
        return min(1.0, max(0.0, clock / fade))
    if phase == PHASE_END and fade > 0.0:
        remaining = boundaries["duration"] - clock
        return min(1.0, max(0.0, remaining / fade))
    return 1.0
