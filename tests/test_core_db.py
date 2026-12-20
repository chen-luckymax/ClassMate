from __future__ import annotations

import sqlite3

import pytest

from classmate.archive import SCHEMA
from classmate.core import Database, SchemaVersionError, append_event, list_events


def test_empty_database_migrates_to_latest(tmp_path):
    db = Database(tmp_path / "classmate.db")
    assert db.initialize() == Database.supported_version()
    with db.read() as conn:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"videos", "submissions", "events", "jobs", "job_stages", "sources", "notes"} <= tables
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert db.initialize() == Database.supported_version()


def test_legacy_database_migrates_without_losing_rows(tmp_path):
    path = tmp_path / "classmate.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO videos (video_id,title,course,first_seen_at,last_seen_at) VALUES (?,?,?,?,?)",
        ("v1", "旧课程", "Go", "2026-01-01T00:00:00", "2026-01-01T00:00:00"),
    )
    conn.execute(
        "INSERT INTO events (kind,ref_type,ref_id,payload,created_at) VALUES (?,?,?,?,?)",
        ("legacy_kind", "video", "v1", '{"a":1}', "2026-01-01T00:00:00"),
    )
    conn.commit()
    conn.close()

    db = Database(path)
    assert db.initialize() == Database.supported_version()
    with db.read() as conn:
        assert conn.execute("SELECT title FROM videos WHERE video_id='v1'").fetchone()[0] == "旧课程"
        event = conn.execute("SELECT * FROM events WHERE kind='legacy_kind'").fetchone()
        assert event["type"] == "legacy_kind"
        assert event["aggregate_type"] == "video"
        events = list_events(conn)
        assert events[0]["type"] == "legacy_kind" and events[0]["payload"] == {"a": 1}


def test_newer_schema_is_refused(tmp_path):
    path = tmp_path / "classmate.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {Database.supported_version() + 5}")
    conn.commit()
    conn.close()
    with pytest.raises(SchemaVersionError):
        Database(path).initialize()


def test_transaction_rolls_back_and_events_commit_atomically(tmp_path):
    db = Database(tmp_path / "classmate.db")
    db.initialize()
    with pytest.raises(RuntimeError):
        with db.transaction() as conn:
            conn.execute(
                "INSERT INTO sources (id,source_key,title,created_at,updated_at) VALUES (?,?,?,?,?)",
                ("s1", "k1", "t", "now", "now"),
            )
            append_event(conn, "source.detected", "source", "s1", {"k": "k1"})
            raise RuntimeError("boom")
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0

    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO sources (id,source_key,title,created_at,updated_at) VALUES (?,?,?,?,?)",
            ("s1", "k1", "t", "now", "now"),
        )
        event = append_event(conn, "source.detected", "source", "s1", {"k": "k1"})
    assert event["seq"] >= 1
    with db.read() as conn:
        events = list_events(conn, after=0, limit=10)
    assert [e["type"] for e in events] == ["source.detected"]


def test_backup_is_consistent_and_restorable(tmp_path):
    path = tmp_path / "classmate.db"
    db = Database(path)
    db.initialize()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO sources (id,source_key,title,created_at,updated_at) VALUES (?,?,?,?,?)",
            ("s1", "k1", "备份测试", "now", "now"),
        )
    backup = db.backup_to(tmp_path / "backups" / "snap.sqlite3")
    restored = Database(backup)
    assert restored.version() == Database.supported_version()
    with restored.read() as conn:
        assert conn.execute("SELECT title FROM sources WHERE id='s1'").fetchone()[0] == "备份测试"
    assert Database.prune_backups(tmp_path / "backups", keep=1) == []


def test_backup_dir_keeps_latest_n(tmp_path):
    db = Database(tmp_path / "classmate.db")
    db.initialize()
    targets = []
    for i in range(3):
        targets.append(db.backup_dir(tmp_path / "backups", keep=2))
        # Use distinct mtimes/names so pruning is deterministic on fast filesystems.
        import os, time

        time.sleep(0.02)
        os.utime(targets[-1], (time.time() + i, time.time() + i))
    remaining = sorted((tmp_path / "backups").glob("classmate-*.sqlite3"))
    assert len(remaining) == 2

def test_read_uses_one_consistent_snapshot(tmp_path):
    db = Database(tmp_path / "classmate.db")
    db.initialize()
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO sources (id,source_key,title,created_at,updated_at) VALUES (?,?,?,?,?)",
            ("s1", "k1", "旧值", "now", "now"),
        )
    with db.read() as reader:
        assert reader.execute("SELECT title FROM sources WHERE id='s1'").fetchone()[0] == "旧值"
        with db.transaction() as writer:
            writer.execute("UPDATE sources SET title='新值' WHERE id='s1'")
        # The read transaction keeps its WAL snapshot until it closes.
        assert reader.execute("SELECT title FROM sources WHERE id='s1'").fetchone()[0] == "旧值"
    with db.read() as reader:
        assert reader.execute("SELECT title FROM sources WHERE id='s1'").fetchone()[0] == "新值"
