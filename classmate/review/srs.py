"""Pure spaced-repetition rules for review items (no IO)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any

MIN_EASE = 1.3
MAX_EASE = 3.0
MAX_INTERVAL_DAYS = 60
_RESULT_LABELS = {"remembered": "记住了", "forgot": "还没掌握"}


def finite_float(value: Any, default: float) -> float:
    if isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def schedule_attempt(
    interval_days: Any,
    ease: Any,
    result: str,
    *,
    now: datetime,
) -> dict[str, Any]:
    """Compute the next review state for one self-grade attempt."""
    if result not in _RESULT_LABELS:
        raise ValueError(f"未知复习结果：{result}")
    interval = max(0.0, finite_float(interval_days, 1.0))
    ease_value = min(MAX_EASE, max(MIN_EASE, finite_float(ease, 2.5)))
    if result == "forgot":
        next_ease = max(MIN_EASE, round(ease_value - 0.2, 2))
        next_interval = 1.0
        last_result = "wrong"
    else:
        next_ease = min(MAX_EASE, round(ease_value + 0.05, 2))
        if interval <= 0:
            next_interval = 1.0
        elif interval < 3.0:
            next_interval = 3.0
        else:
            next_interval = float(min(MAX_INTERVAL_DAYS, max(3, round(interval * next_ease))))
        last_result = "correct"
    due = now + timedelta(days=next_interval)
    return {
        "interval_days": next_interval,
        "ease": next_ease,
        "last_result": last_result,
        "due_at": due.isoformat(timespec="seconds"),
    }


def classify_stage(last_result: str, due_at: Any, *, now: datetime) -> str:
    """Map a stored review item onto the three UI stages."""
    if (last_result or "").strip().lower() == "mastered":
        return "mastered"
    raw = str(due_at or "").strip()
    if not raw:
        return "due"
    try:
        due = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return "due"
    if due.tzinfo is not None and now.tzinfo is None:
        now = now.replace(tzinfo=due.tzinfo)
    return "due" if due <= now else "scheduled"


def days_until(due_at: Any, *, now: datetime) -> int:
    raw = str(due_at or "").strip()
    if not raw:
        return 0
    try:
        due = datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return 0
    if due.tzinfo is not None and now.tzinfo is None:
        now = now.replace(tzinfo=due.tzinfo)
    return max(0, math.ceil((due - now).total_seconds() / 86400.0))