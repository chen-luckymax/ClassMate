"""P6.3 study statistics: recording idempotency, clamping, attribution and breakdown."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from classmate.config import Settings
from classmate.core import Database, ValidationError
from classmate.core.migrations import MIGRATIONS, apply_migrations
from classmate.study_stats import get_study_stats, record_study


def _settings(tmp_path: Path) -> Settings:
    return Settings(root=tmp_path, data_dir=tmp_path / "data")


def _db(tmp_path: Path) -> Database:
    settings = _settings(tmp_path)
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    return db


def test_record_study_idempotent_duplicate_does_not_accumulate(tmp_path: Path):
    db = _db(tmp_path)
    started = "2026-12-19T11:00:00"
    first = record_study(db, 30, "classroom", run_id="run_1", started_at=started, dedupe_key="client-a:1")
    second = record_study(db, 30, "classroom", run_id="run_1", started_at=started, dedupe_key="client-a:1")
    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["accepted_seconds"] == first["accepted_seconds"] == 30.0
    # Fixed clock keeps this test independent of the wall-clock date.
    stats = get_study_stats(db, now=datetime(2026, 12, 19, 12, 0, 0))
    assert abs(stats["today_minutes"] - 30.0 / 60.0) < 1e-9
    assert stats["breakdown"]["by_source"]["classroom"] == pytest.approx(30.0 / 60.0)


def test_record_study_clamps_and_rejects_bad_inputs(tmp_path: Path):
    db = _db(tmp_path)
    low = record_study(db, 0, "auto")
    assert low["accepted_seconds"] == 1.0
    high = record_study(db, 99_999, "auto")
    assert high["accepted_seconds"] == 3600.0
    with pytest.raises(ValidationError):
        record_study(db, "not-a-number", "auto")
    with pytest.raises(ValidationError):
        record_study(db, 10, "nope")
    with pytest.raises(ValidationError):
        record_study(db, float("inf"), "auto")


def test_study_stats_manual_auto_breakdown_by_source(tmp_path: Path):
    db = _db(tmp_path)
    # Pass an explicit start time: relying on "today" made this test fail from
    # midnight onward whenever the fixed ``now`` below was yesterday.
    started = "2026-12-19T11:00:00"
    record_study(db, 60, "manual", started_at=started)
    record_study(db, 60, "focus", started_at=started)
    record_study(db, 120, "auto", started_at=started)
    record_study(db, 120, "classroom", started_at=started)
    now = datetime(2026, 12, 19, 12, 0, 0)
    stats = get_study_stats(db, now=now)
    breakdown = stats["breakdown"]
    assert breakdown["manual_minutes"] == pytest.approx(2.0)
    assert breakdown["auto_minutes"] == pytest.approx(4.0)
    by_source = breakdown["by_source"]
    assert by_source["manual"] == pytest.approx(1.0)
    assert by_source["focus"] == pytest.approx(1.0)
    assert by_source["auto"] == pytest.approx(2.0)
    assert by_source["classroom"] == pytest.approx(2.0)
    assert len(stats["days"]) == 7
    assert stats["streak_days"] >= 1


def test_cross_day_session_attributed_to_start_day(tmp_path: Path):
    db = _db(tmp_path)
    record = record_study(
        db,
        240,
        "focus",
        started_at="2026-12-18T23:30:00",
        ended_at="2026-12-19T00:10:00",
    )
    # Attribution follows the start timestamp, not the end that crosses midnight.
    assert record["date"] == "2026-12-18"
    stats = get_study_stats(db, now=datetime(2026, 12, 19, 12, 0, 0))
    day_map = {item["date"]: item["minutes"] for item in stats["days"]}
    assert day_map["2026-12-18"] == pytest.approx(4.0)
    assert day_map["2026-12-19"] == pytest.approx(0.0)


def test_focus_sessions_merge_into_study_stats(tmp_path: Path):
    db = _db(tmp_path)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO focus_sessions (id, started_at, finished_at, minutes, label, source_ref) "
            "VALUES (?,?,?,?,?,?)",
            ("f1", "2026-12-19T09:00:00", "2026-12-19T09:25:00", 25.0, "focus", "test"),
        )
    record_study(db, 120, "auto", started_at="2026-12-19T11:30:00")
    stats = get_study_stats(db, now=datetime(2026, 12, 19, 12, 0, 0))
    # 25 manual focus minutes + 2 auto minutes.
    assert stats["today_minutes"] == pytest.approx(27.0)
    assert stats["breakdown"]["manual_minutes"] == pytest.approx(25.0)
    assert stats["breakdown"]["auto_minutes"] == pytest.approx(2.0)


def test_record_study_without_started_at_uses_real_today_but_fixed_now_ignores_it(tmp_path: Path):
    """Anti-regression: omission of started_at writes the real date, so tests
    that assert a historical ``now`` must pass started_at explicitly."""
    db = _db(tmp_path)
    record = record_study(db, 60, "auto")
    assert record["date"] == datetime.now().date().isoformat()
    # A fixed historical stats query must not accidentally count today's row.
    legacy_day = datetime(2000, 1, 2, 12, 0, 0)
    stats = get_study_stats(db, now=legacy_day)
    assert stats["today_minutes"] == 0.0


def test_migration_v6_to_v7_keeps_old_rows_and_adds_columns(tmp_path: Path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path, isolation_level=None)
    # Replay only migrations up to v6 to reconstruct an old-style database.
    for version, _, apply in MIGRATIONS:
        if version <= 6:
            apply(conn)
    conn.execute("PRAGMA user_version = 6")
    conn.execute(
        "INSERT INTO review_items "
        "(id, item_key, question, answer, concept, due_at, interval_days, ease, last_result, "
        "source_ref, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            "rev_old", "old_key", "旧题", "旧答案", "概念", "2026-12-20T09:00:00",
            1.0, 2.5, "wrong", "run_old", "2026-12-16T09:00:00", "2026-12-16T09:00:00",
        ),
    )
    conn.execute(
        "INSERT INTO focus_sessions (id, started_at, finished_at, minutes, label, source_ref) "
        "VALUES (?,?,?,?,?,?)",
        ("f_old", "2026-12-16T09:00:00", "2026-12-16T09:20:00", 20.0, "focus", "test"),
    )
    conn.commit()

    assert apply_migrations(conn) == Database.supported_version()
    row = conn.execute("SELECT item_key, last_result FROM review_items WHERE item_key='old_key'").fetchone()
    assert row is not None and row[1] == "wrong"
    columns = {str(r[1]) for r in conn.execute("PRAGMA table_info(review_items)")}
    assert {"starred", "needs_work", "times_reviewed", "correct_count", "last_reviewed_at", "source_title"} <= columns
    tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"study_sessions", "review_answers", "chat_messages"} <= tables
    focus = conn.execute("SELECT minutes FROM focus_sessions WHERE id='f_old'").fetchone()
    assert float(focus[0]) == 20.0
    conn.close()
