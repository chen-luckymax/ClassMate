"""Local focus-session journal (Qt-free) and today's summary."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .utils import atomic_write_json, read_json

JOURNAL_VERSION = 1
MAX_EVENTS = 200


def _iso(moment: datetime | None = None) -> str:
    return (moment or datetime.now()).isoformat(timespec="seconds")


def record_focus_event(
    path: str | Path,
    *,
    kind: str,
    planned_seconds: int,
    elapsed_seconds: int,
    completed: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Append one focus/break session; returns the updated store."""
    path = Path(path)
    data = read_json(path, {}) or {}
    events = data.get("events") if isinstance(data, dict) else []
    if not isinstance(events, list):
        events = []
    moment = now or datetime.now()
    event = {
        "kind": "break" if str(kind) == "break" else "focus",
        "planned_seconds": max(1, int(planned_seconds)),
        "elapsed_seconds": max(0, int(elapsed_seconds)),
        "completed": bool(completed),
        "minutes": round(max(0, int(elapsed_seconds)) / 60.0, 1),
        "finished_at": _iso(moment),
        "date": moment.date().isoformat(),
    }
    events.append(event)
    data = {"version": JOURNAL_VERSION, "events": events[-MAX_EVENTS:]}
    try:
        atomic_write_json(path, data)
    except Exception:
        pass
    return data


def summarize_focus(path: str | Path, *, today: str | None = None) -> dict[str, Any]:
    """Aggregate completed focus sessions for today, this week and all time."""
    data = read_json(path, {}) or {}
    events = data.get("events") if isinstance(data, dict) else []
    if not isinstance(events, list):
        events = []
    today_date = datetime.strptime(today, "%Y-%m-%d").date() if today else datetime.now().date()
    week_start = today_date - timedelta(days=6)
    today_key = today_date.isoformat()
    today_sessions = 0
    today_minutes = 0.0
    today_break_minutes = 0.0
    week_minutes = 0.0
    total_minutes = 0.0
    focus_dates: set[str] = set()
    for event in events:
        if not isinstance(event, dict):
            continue
        date_text = str(event.get("date") or str(event.get("finished_at") or "")[:10])
        kind = str(event.get("kind") or "focus")
        completed = bool(event.get("completed"))
        minutes = float(event.get("minutes") or 0.0)
        try:
            date_value = datetime.strptime(date_text, "%Y-%m-%d").date()
        except ValueError:
            continue
        if kind == "focus":
            if completed:
                total_minutes += minutes
                focus_dates.add(date_text)
                if week_start <= date_value <= today_date:
                    week_minutes += minutes
                if date_text == today_key:
                    today_sessions += 1
                    today_minutes += minutes
        elif completed and date_text == today_key:
            today_break_minutes += minutes
    streak = 0
    cursor = today_date
    if today_key not in focus_dates:
        cursor = today_date - timedelta(days=1)
    while cursor.isoformat() in focus_dates:
        streak += 1
        cursor -= timedelta(days=1)
    return {
        "today": today_key,
        "today_sessions": today_sessions,
        "today_minutes": round(today_minutes, 1),
        "today_break_minutes": round(today_break_minutes, 1),
        "week_minutes": round(week_minutes, 1),
        "total_minutes": round(total_minutes, 1),
        "streak_days": streak,
    }


def summary_line(summary: dict[str, Any]) -> str:
    today_minutes = float(summary.get("today_minutes") or 0)
    if today_minutes <= 0:
        return ""
    sessions = int(summary.get("today_sessions") or 0)
    shown = int(today_minutes) if abs(today_minutes - int(today_minutes)) < 0.05 else round(today_minutes, 1)
    text = f"🍅 今日专注 {sessions} 次 · {shown} 分钟"
    streak = int(summary.get("streak_days") or 0)
    if streak >= 2:
        text += f" · 连续 {streak} 天"
    return text