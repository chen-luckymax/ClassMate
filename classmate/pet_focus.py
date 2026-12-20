"""Focus / break timer for the desktop companion, kept pure and Qt-free.

A focus session is deliberately *not* persisted across restarts: a half-finished
25-minute pomodoro silently resumed tomorrow would mislead the learner. Only the
preferences (DND, reduced motion) live in ``pet_ui.json``; the running countdown
lives in memory and is mirrored to ``desktop_state.json`` for self-check.
"""

from __future__ import annotations

import math
import time
from typing import Any

FOCUS_SECONDS = 25 * 60
BREAK_SECONDS = 5 * 60
KINDS = ("focus", "break")


def _now(now: float | None) -> float:
    return time.monotonic() if now is None else float(now)


def format_clock(seconds: int) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class FocusTimer:
    """One active countdown (focus or break) with a monotonic deadline."""

    def __init__(self, *, focus_seconds: int = FOCUS_SECONDS, break_seconds: int = BREAK_SECONDS) -> None:
        self.focus_seconds = max(1, int(focus_seconds))
        self.break_seconds = max(1, int(break_seconds))
        self.kind = ""
        self.duration = 0
        self.ends_at: float | None = None
        self.rounds_completed = 0

    def active(self) -> bool:
        return bool(self.kind) and self.ends_at is not None

    def duration_for(self, kind: str) -> int:
        if kind == "focus":
            return self.focus_seconds
        if kind == "break":
            return self.break_seconds
        raise ValueError(f"unknown focus kind: {kind!r}")

    def start(
        self,
        kind: str = "focus",
        now: float | None = None,
        *,
        duration_seconds: int | None = None,
    ) -> bool:
        """Start a countdown.

        ``duration_seconds`` overrides the configured default for this single
        session (e.g. a learner asking for 45 minutes); it is floored at one
        second. ``None`` uses :meth:`duration_for`.
        """
        if duration_seconds is None:
            duration = self.duration_for(kind)
        else:
            duration = max(1, int(duration_seconds))
        self.kind = kind
        self.duration = duration
        self.ends_at = _now(now) + duration
        return True

    def stop(self) -> None:
        self.kind = ""
        self.duration = 0
        self.ends_at = None

    def remaining(self, now: float | None = None) -> int:
        if not self.active():
            return 0
        return max(0, int(math.ceil(float(self.ends_at) - _now(now))))

    def tick(self, now: float | None = None) -> str:
        """Return the finished kind once (``"focus"`` / ``"break"``), else ``""``."""
        if not self.active():
            return ""
        if _now(now) < float(self.ends_at):
            return ""
        finished = self.kind
        if finished == "focus":
            self.rounds_completed += 1
        self.stop()
        return finished

    def label(self) -> str:
        return {"focus": "专注中", "break": "休息中"}.get(self.kind, "")

    def status_text(self, now: float | None = None) -> str:
        if not self.active():
            return ""
        icon = "🍅" if self.kind == "focus" else "☕"
        return f"{icon} {self.label()} {format_clock(self.remaining(now))}"

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        return {
            "active": self.active(),
            "kind": self.kind,
            "duration": self.duration,
            "remaining": self.remaining(now),
            "text": self.status_text(now),
            "rounds_completed": self.rounds_completed,
        }