"""Desktop auto-focus: follow the learner when they keep watching a course.

The tracker is deliberately Qt-free and clock-injectable so the enter/exit
state machine and its session summary can be tested against a fake watching
snapshot without a real window, an LLM, or any focus theft.

In the current design:

- Enter after ~25s of continuous active watching (fresh + playing course
  beacon, or a matched foreground course window).
- Exit after ~150s of the watching signal going stale / pausing / leaving.
- Manual tomato focus (``start_focus``) is untouched and must not conflict with
  this auto session.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

ENTER_AFTER_SECONDS = 25.0
EXIT_AFTER_SECONDS = 150.0


@dataclass(frozen=True)
class AutoFocusSummary:
    """What one completed auto-focus session looked like."""

    seconds: float
    run_count: int
    run_ids: list[str]
    message: str


@dataclass
class AutoFocusTracker:
    """State machine for the passive follow-along session."""

    enabled: bool = True
    enter_after: float = ENTER_AFTER_SECONDS
    exit_after: float = EXIT_AFTER_SECONDS
    clock: Callable[[], float] = field(default=lambda: __import__("time").monotonic())
    active: bool = False
    watching_since: float | None = None
    last_seen: float | None = None
    session_started: float | None = None
    session_run_ids: list[str] = field(default_factory=list)
    last_summary: AutoFocusSummary | None = None

    def set_enabled(self, enabled: bool) -> None:
        """Toggle the passive session; disabling immediately ends it."""
        self.enabled = bool(enabled)
        if not self.enabled:
            self._end_session()

    def observe(
        self,
        *,
        watching: dict[str, Any] | None,
        matched_run_id: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        """Feed one observation; return an event description.

        Event is ``"enter"``, ``"exit"`` or ``"none"``. ``exit`` carries the
        :class:`AutoFocusSummary` on ``summary``.
        """
        now = self.clock() if now is None else now
        watching = watching or {}
        actively_watching = bool(
            watching.get("fresh")
            and watching.get("playing")
            and watching.get("has_video")
        ) or bool(str(matched_run_id or "").strip())

        if not self.enabled:
            if self.active:
                self._end_session()
                return {"event": "exit", "summary": self.last_summary}
            return {"event": "none", "summary": None}

        if actively_watching:
            self.last_seen = now
            if not self.active:
                if self.watching_since is None:
                    self.watching_since = now
                elif now - self.watching_since >= self.enter_after:
                    self._start_session(now, matched_run_id)
                    return {"event": "enter", "summary": None}
            else:
                self._note_run(matched_run_id)
            return {"event": "none", "summary": None}

        if self.active:
            if self.last_seen is None:
                self.last_seen = now
            elif now - self.last_seen >= self.exit_after:
                self._end_session()
                return {"event": "exit", "summary": self.last_summary}
        else:
            self.watching_since = None
        return {"event": "none", "summary": None}

    def _start_session(self, now: float, matched_run_id: str) -> None:
        self.active = True
        self.session_started = now
        self.session_run_ids = []
        self.last_seen = now
        self.watching_since = None
        self._note_run(matched_run_id)

    def _note_run(self, matched_run_id: str) -> None:
        run_id = str(matched_run_id or "").strip()
        if run_id and run_id not in self.session_run_ids:
            self.session_run_ids.append(run_id)

    def _end_session(self) -> None:
        if self.session_started is not None:
            ended = self.clock()
            seconds = max(0.0, round(ended - self.session_started, 1))
            run_ids = list(self.session_run_ids)
            minutes = seconds / 60.0
            minutes_label = f"{minutes:.1f}" if minutes < 10 else f"{minutes:.0f}"
            self.last_summary = AutoFocusSummary(
                seconds=seconds,
                run_count=len(run_ids),
                run_ids=run_ids,
                message=f"刚才专注学习 {minutes_label} 分钟，看了 {len(run_ids)} 节课/段。",
            )
        self.active = False
        self.session_started = None
        self.session_run_ids = []
        self.watching_since = None
        self.last_seen = None
