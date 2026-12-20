"""Shared study-time recording and aggregated statistics (P6.3 F5/G1).

Two storage sources feed the statistics:

- ``focus_sessions``: legacy manual focus blocks recorded by the desktop pet
  (``label = 'focus'``), kept for backward compatibility.
- ``study_sessions``: heartbeat/auto study sessions reported through the
  study API or internal callers, each tagged with a ``source``.

Manual minutes count the legacy focus blocks plus study sessions tagged
``focus``/``manual``; auto minutes count the remaining study-session
heartbeats (classroom / review / quiz / auto). The ``by_source`` breakdown
keeps every reported source visible instead of collapsing it into one bucket.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from .core import Database, ValidationError, new_id, now_iso

STUDY_SOURCES: tuple[str, ...] = ("classroom", "review", "quiz", "auto", "focus", "manual")
MANUAL_SOURCES: frozenset[str] = frozenset({"focus", "manual"})
AUTO_SOURCES: frozenset[str] = frozenset({"auto", "classroom", "review", "quiz"})

_MIN_SECONDS = 1.0
_MAX_SECONDS = 3600.0
_DAY_FMT = "%Y-%m-%d"


def _clamp_seconds(value: Any) -> float:
    if isinstance(value, bool):
        raise ValidationError("seconds 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError("seconds 必须是数字") from exc
    if not math.isfinite(number):
        raise ValidationError("seconds 必须是有限数字")
    return min(_MAX_SECONDS, max(_MIN_SECONDS, number))


def _clean_source(source: Any) -> str:
    if not isinstance(source, str):
        raise ValidationError("source 必须是字符串")
    cleaned = source.strip()
    if cleaned not in STUDY_SOURCES:
        raise ValidationError(
            f"source 只能是 {'/'.join(STUDY_SOURCES)}",
            details={"source": source},
        )
    return cleaned


def _parse_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return None


def _attribution_date(started_at: Any, ended_at: Any, now: datetime) -> str:
    dt = _parse_dt(started_at) or _parse_dt(ended_at) or now
    return dt.date().isoformat()


def record_study(
    db: Database,
    seconds: Any,
    source: Any,
    *,
    run_id: str = "",
    started_at: Any = None,
    ended_at: Any = None,
    dedupe_key: str = "",
) -> dict[str, Any]:
    """Record one study session/heartbeat slice.

    Idempotent: when a non-empty ``dedupe_key`` already exists the prior row
    is returned without accumulating again. Non-finite/non-numeric seconds are
    rejected; out-of-range seconds are clamped to ``1..3600``.

    Returns a dict with ``accepted_seconds``, ``source``, ``date``,
    ``dedupe_key`` and ``duplicate``.
    """
    cleaned_source = _clean_source(source)
    accepted = _clamp_seconds(seconds)
    run_id = str(run_id or "").strip()[:160]
    dedupe_key = str(dedupe_key or "").strip()[:160]
    now = datetime.now()
    started_text = str(started_at) if started_at else now_iso()
    ended_text = str(ended_at) if ended_at else None
    attribution = _attribution_date(started_text, ended_text, now)

    with db.transaction() as conn:
        if dedupe_key:
            existing = conn.execute(
                "SELECT id, source, seconds, started_at, ended_at, dedupe_key, created_at "
                "FROM study_sessions WHERE dedupe_key = ?",
                (dedupe_key,),
            ).fetchone()
            if existing is not None:
                return {
                    "id": str(existing["id"]),
                    "accepted_seconds": float(existing["seconds"] or 0.0),
                    "source": str(existing["source"] or ""),
                    "date": attribution,
                    "dedupe_key": str(existing["dedupe_key"] or ""),
                    "duplicate": True,
                }
        row_id = new_id("study")
        conn.execute(
            "INSERT INTO study_sessions "
            "(id, source, run_id, seconds, started_at, ended_at, dedupe_key, meta_json, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                row_id,
                cleaned_source,
                run_id,
                accepted,
                started_text,
                ended_text,
                dedupe_key,
                json.dumps({"run_id": run_id}, ensure_ascii=False),
                now_iso(),
            ),
        )
    return {
        "id": row_id,
        "accepted_seconds": accepted,
        "source": cleaned_source,
        "date": attribution,
        "dedupe_key": dedupe_key,
        "duplicate": False,
    }


def focus_minutes_by_date(conn: sqlite3.Connection, start: str, today: str) -> dict[str, float]:
    rows = conn.execute(
        "SELECT substr(finished_at, 1, 10) AS d, COALESCE(SUM(minutes), 0) AS m "
        "FROM focus_sessions WHERE label = 'focus' AND finished_at IS NOT NULL "
        "AND substr(finished_at, 1, 10) BETWEEN ? AND ? GROUP BY d",
        (start, today),
    ).fetchall()
    return {str(row["d"]): float(row["m"] or 0.0) for row in rows}


def study_rows_window(conn: sqlite3.Connection, start: str, today: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT substr(started_at, 1, 10) AS d, source, COALESCE(SUM(seconds), 0) AS s "
        "FROM study_sessions WHERE substr(started_at, 1, 10) BETWEEN ? AND ? "
        "GROUP BY d, source",
        (start, today),
    ).fetchall()


def aggregate(
    *,
    now: datetime,
    focus_by_date: dict[str, float],
    study_rows: list[Any],
    active_dates: set[str],
) -> dict[str, Any]:
    """Pure aggregation over supplied focus/study rows (no DB access)."""
    today = now.date()
    start = today - timedelta(days=6)
    today_text = today.isoformat()

    study_minutes_by_date: dict[str, float] = {}
    study_minutes_by_source: dict[str, float] = {source: 0.0 for source in STUDY_SOURCES}
    study_dates: set[str] = set()
    for row in study_rows:
        day = str(row["d"] or "")
        source = str(row["source"] or "")
        minutes = float(row["s"] or 0.0) / 60.0
        if not day:
            continue
        study_minutes_by_date[day] = study_minutes_by_date.get(day, 0.0) + minutes
        if source in study_minutes_by_source:
            study_minutes_by_source[source] += minutes
        study_dates.add(day)

    days: list[dict[str, Any]] = []
    by_date_total: dict[str, float] = {}
    for offset in range(7):
        day = (start + timedelta(days=offset)).isoformat()
        minutes = round(focus_by_date.get(day, 0.0) + study_minutes_by_date.get(day, 0.0), 1)
        by_date_total[day] = minutes
        days.append({"date": day, "minutes": minutes})

    today_minutes = by_date_total.get(today_text, 0.0)
    week_minutes = round(sum(item["minutes"] for item in days), 1)

    active = active_dates | study_dates
    streak = 0
    cursor = today if today_text in active else today - timedelta(days=1)
    while cursor.isoformat() in active:
        streak += 1
        cursor -= timedelta(days=1)

    manual_minutes = sum(focus_by_date.values()) + sum(
        study_minutes_by_source[source] for source in MANUAL_SOURCES
    )
    auto_minutes = sum(study_minutes_by_source[source] for source in AUTO_SOURCES)
    breakdown = {
        "manual_minutes": round(manual_minutes, 1),
        "auto_minutes": round(auto_minutes, 1),
        "by_source": {
            source: round(minutes, 1) for source, minutes in study_minutes_by_source.items()
        },
    }

    return {
        "today_minutes": round(today_minutes, 1),
        "week_minutes": week_minutes,
        "streak_days": streak,
        "days": days,
        "breakdown": breakdown,
    }


def get_study_stats(db: Database, now: datetime | None = None) -> dict[str, Any]:
    """Aggregate study minutes for today, the last 7 days, streak and breakdown."""
    now = now or datetime.now()
    today = now.date()
    start = today - timedelta(days=6)
    start_text = start.isoformat()
    today_text = today.isoformat()

    with db.read() as conn:
        focus_by_date = focus_minutes_by_date(conn, start_text, today_text)
        study_rows = study_rows_window(conn, start_text, today_text)
        # All focus dates ever, for streak calculation.
        focus_dates = {
            str(row[0])
            for row in conn.execute(
                "SELECT DISTINCT substr(finished_at, 1, 10) AS d FROM focus_sessions "
                "WHERE label = 'focus' AND finished_at IS NOT NULL AND substr(finished_at, 1, 10) <= ?",
                (today_text,),
            ).fetchall()
        }
    return aggregate(now=now, focus_by_date=focus_by_date, study_rows=study_rows, active_dates=focus_dates)
