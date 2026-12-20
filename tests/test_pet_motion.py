"""Pure tests for the A4 action phase split and ease envelope."""

from __future__ import annotations

import math

from classmate import pet_motion as motion
from classmate.pet_animations import ACTIONS, POSE_FADE_SECONDS


def test_phased_actions_are_explicit_subset():
    assert motion.supports_phases("jump")
    assert motion.supports_phases("wave")
    assert motion.supports_phases("eat")
    assert not motion.supports_phases("idle")
    assert not motion.supports_phases("dance")


def test_unknown_action_and_zero_duration_hold_loop():
    assert motion.phase_at("dance", 0.0, 2.0) == motion.PHASE_LOOP
    assert motion.phase_at("jump", 0.0, 0.0) == motion.PHASE_LOOP


def test_boundaries_inside_duration_and_ordered():
    duration = ACTIONS["jump"].duration
    bounds = motion.phase_boundaries(duration)
    assert bounds["duration"] == duration
    assert 0.0 <= bounds["loop"] <= bounds["end"] <= duration
    assert bounds["fade"] <= duration / 2.0


def test_phase_walks_start_loop_end():
    duration = ACTIONS["wave"].duration
    fade = POSE_FADE_SECONDS
    assert motion.phase_at("wave", 0.0, duration) == motion.PHASE_START
    mid = duration / 2.0
    assert motion.phase_at("wave", mid, duration) == motion.PHASE_LOOP
    end_t = duration - fade / 2.0
    assert motion.phase_at("wave", end_t, duration) == motion.PHASE_END


def test_start_envelope_ramps_up_monotonically():
    duration = ACTIONS["eat"].duration
    fade = POSE_FADE_SECONDS
    samples = [0.0, fade / 2.0, fade, duration]
    values = [motion.envelope(motion.PHASE_START, t, duration) for t in samples]
    assert values[0] == 0.0
    assert values[-1] == 1.0
    assert all(a <= b for a, b in zip(values, values[1:]))
    assert all(0.0 <= v <= 1.0 for v in values)


def test_end_envelope_ramps_down_monotonically():
    duration = ACTIONS["jump"].duration
    fade = POSE_FADE_SECONDS
    samples = [duration - fade, duration - fade / 2.0, duration]
    values = [motion.envelope(motion.PHASE_END, t, duration) for t in samples]
    assert values[0] == 1.0
    assert values[-1] == 0.0
    assert all(a >= b for a, b in zip(values, values[1:]))


def test_loop_envelope_holds_one():
    duration = ACTIONS["wave"].duration
    for t in (0.0, duration / 2.0, duration):
        assert motion.envelope(motion.PHASE_LOOP, t, duration) == 1.0


def test_envelope_clamps_and_is_finite():
    duration = ACTIONS["eat"].duration
    for t in (-1.0, duration + 1.0, duration / 2.0):
        value = motion.envelope(motion.PHASE_START, t, duration)
        assert 0.0 <= value <= 1.0
        assert math.isfinite(value)
    unknown = motion.envelope("not-a-phase", 0.0, duration)
    assert unknown == 1.0
