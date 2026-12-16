"""Idle action scheduling, cooldowns and quiet gates for the desktop pet.

Keeping this logic in a small pure module makes the "when should 小页 act on
her own" rules testable without Qt, and stops PetWindow from scattering
timers, cooldown checks and silence conditions across event handlers.
"""

from __future__ import annotations

import random

from .pet_animations import ACTIONS, IDLE_ACTION_KEYS, choose_idle_action

INITIAL_IDLE_DELAY: tuple[float, float] = (5.0, 8.0)
IDLE_GAP_RANGE: tuple[float, float] = (6.0, 11.0)
MIN_ACTION_COOLDOWN = 16.0
MAX_ACTION_COOLDOWN = 42.0


class IdleDirector:
    """Single owner of idle timing: weights live in ACTIONS, cadence here."""

    def __init__(
        self,
        rng: random.Random | None = None,
        *,
        now: float = 0.0,
        initial_delay: tuple[float, float] = INITIAL_IDLE_DELAY,
    ) -> None:
        self._rng = rng if rng is not None else random.Random()
        self._next_at = float(now) + self._rng.uniform(*initial_delay)
        self._cooldown_until: dict[str, float] = {}
        self._last_action: str | None = None

    @property
    def next_at(self) -> float:
        return self._next_at

    @property
    def last_action(self) -> str | None:
        return self._last_action

    def defer(self, now: float, delay: float | tuple[float, float] | None = None) -> None:
        """Push the next idle action back (after drag/throw/leaving quiet)."""
        if delay is None:
            seconds = self._rng.uniform(*IDLE_GAP_RANGE)
        elif isinstance(delay, tuple):
            seconds = self._rng.uniform(*delay)
        else:
            seconds = max(0.0, float(delay))
        self._next_at = float(now) + seconds

    def action_cooldown(self, key: str) -> float:
        spec = ACTIONS.get(key)
        if spec is None:
            return MIN_ACTION_COOLDOWN
        return min(MAX_ACTION_COOLDOWN, max(MIN_ACTION_COOLDOWN, spec.duration * 4.0))

    def note_action(self, key: str, now: float) -> None:
        """Record an action started from the menu or by an idle trigger."""
        now = float(now)
        spec = ACTIONS.get(key)
        if spec is None:
            return
        cooldown = self.action_cooldown(key)
        self._cooldown_until[key] = max(self._cooldown_until.get(key, 0.0), now + cooldown)
        self._last_action = key
        self._next_at = now + spec.duration + self._rng.uniform(*IDLE_GAP_RANGE)

    def is_cooling(self, key: str, now: float) -> bool:
        return self._cooldown_until.get(key, 0.0) > float(now)

    def available(self, now: float) -> tuple[str, ...]:
        moment = float(now)
        return tuple(key for key in IDLE_ACTION_KEYS if not self.is_cooling(key, moment))

    def take(
        self,
        now: float,
        *,
        blocked: bool = False,
        busy: bool = False,
        interactive: bool = False,
        reactive: bool = False,
    ) -> str | None:
        """Return a due, allowed idle action, or None without changing schedule."""
        moment = float(now)
        if blocked or busy or interactive or reactive:
            return None
        if moment < self._next_at:
            return None
        available = self.available(moment)
        if not available:
            soonest = min(self._cooldown_until.values(), default=moment + IDLE_GAP_RANGE[0])
            self._next_at = max(moment + 0.05, soonest)
            return None
        key = choose_idle_action(
            self._rng,
            exclude=self._last_action,
            allowed=set(available),
        )
        self.note_action(key, moment)
        return key