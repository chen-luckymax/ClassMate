"""Pure tests for the desktop pet idle director (no Qt needed)."""

from __future__ import annotations

import random

from classmate.pet_animations import ACTIONS, IDLE_ACTION_KEYS
from classmate.pet_director import IDLE_GAP_RANGE, IdleDirector


def test_idle_director_schedules_gates_and_cools_down():
    director = IdleDirector(random.Random(3), now=100.0, initial_delay=(5.0, 8.0))
    planned = director.next_at
    assert 105.0 <= planned <= 108.0
    assert director.take(planned - 0.01) is None

    # Gates never consume the scheduled slot.
    assert director.take(planned, blocked=True) is None
    assert director.next_at == planned
    assert director.take(planned, busy=True) is None
    assert director.take(planned, interactive=True) is None
    assert director.take(planned, reactive=True) is None
    assert director.next_at == planned

    key = director.take(planned)
    assert key in IDLE_ACTION_KEYS
    assert director.last_action == key
    assert director.is_cooling(key, planned)
    duration = ACTIONS[key].duration
    assert planned + duration + IDLE_GAP_RANGE[0] - 1e-6 <= director.next_at
    assert director.next_at <= planned + duration + IDLE_GAP_RANGE[1] + 1e-6
    assert key not in director.available(director.next_at)
    assert key in director.available(planned + 120.0)


def test_idle_director_never_repeats_when_alternatives_exist():
    director = IdleDirector(random.Random(5), now=0.0, initial_delay=(0.0, 0.0))
    previous = None
    now = 0.0
    for _ in range(30):
        key = director.take(now)
        assert key is not None
        assert key != previous
        previous = key
        now = director.next_at


def test_idle_director_waits_for_cooldown_when_all_actions_cooling():
    director = IdleDirector(random.Random(7), now=0.0, initial_delay=(0.0, 0.0))
    for key in IDLE_ACTION_KEYS:
        director.note_action(key, 0.0)
    director.defer(0.0, 0.0)
    assert director.take(0.0) is None
    assert director.next_at > 0.0
    assert director.take(director.next_at) in IDLE_ACTION_KEYS


def test_idle_director_manual_action_preempts_and_restarts_cooldown():
    director = IdleDirector(random.Random(1), now=10.0, initial_delay=(1.0, 1.0))
    director.note_action("eat", 10.0)
    assert director.last_action == "eat"
    assert director.is_cooling("eat", 12.0)
    assert director.next_at > 10.0 + ACTIONS["eat"].duration + IDLE_GAP_RANGE[0] - 1e-6
    # A newer manual action preempts the old schedule and cooldown bookkeeping.
    director.note_action("wave", 20.0)
    assert director.last_action == "wave"
    assert director.is_cooling("wave", 21.0)
    assert director.next_at > 20.0 + ACTIONS["wave"].duration + IDLE_GAP_RANGE[0] - 1e-6