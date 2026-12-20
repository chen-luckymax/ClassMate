"""Regression: ``Database.read()`` is one consistent WAL read snapshot.

An external review claimed ``get_study_stats`` ran three SELECTs without a
snapshot transaction. ``Database.read()`` already issues ``BEGIN``; these tests
pin that behaviour so the three queries can never silently drift onto different
states while a heartbeat writes concurrently.
"""

from __future__ import annotations

from pathlib import Path

from classmate.config import Settings
from classmate.core import Database


def _db(tmp_path: Path) -> Database:
    settings = Settings(root=tmp_path, data_dir=tmp_path / "data")
    db = Database(settings.data_dir / "classmate.db")
    db.initialize()
    return db


def test_read_transaction_sees_one_stable_snapshot_across_queries(tmp_path: Path):
    db = _db(tmp_path)
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO review_items (id, item_key, question, answer, concept, due_at, "
            "interval_days, ease, last_result, source_ref, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "r1", "key1", "q", "a", "c", "2026-12-19T09:00:00",
                1.0, 2.5, "wrong", "run", "2026-12-19T09:00:00", "2026-12-19T09:00:00",
            ),
        )
    # A pre-existing row in another table the stats query also reads.
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO study_sessions (id, source, run_id, seconds, started_at, ended_at, "
            "dedupe_key, meta_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "s1", "auto", "run", 60.0, "2026-12-19T09:00:00", None,
                "k1", "{}", "2026-12-19T09:00:00",
            ),
        )

    with db.read() as conn:
        assert conn.in_transaction, "read() must open an explicit transaction"
        first_review = conn.execute("SELECT last_result FROM review_items WHERE id='r1'").fetchone()[0]
        first_study = conn.execute("SELECT seconds FROM study_sessions WHERE id='s1'").fetchone()[0]

        # A concurrent writer commits while the reader transaction is open.
        with db.transaction() as writer:
            writer.execute("UPDATE review_items SET last_result='correct' WHERE id='r1'")
            writer.execute("UPDATE study_sessions SET seconds=120.0 WHERE id='s1'")

        # The same read transaction still observes the original snapshot.
        second_review = conn.execute("SELECT last_result FROM review_items WHERE id='r1'").fetchone()[0]
        second_study = conn.execute("SELECT seconds FROM study_sessions WHERE id='s1'").fetchone()[0]
        assert (first_review, first_study) == ("wrong", 60.0)
        assert (second_review, second_study) == ("wrong", 60.0)

    # A fresh read sees the committed update.
    with db.read() as conn:
        assert conn.execute("SELECT last_result FROM review_items WHERE id='r1'").fetchone()[0] == "correct"
        assert conn.execute("SELECT seconds FROM study_sessions WHERE id='s1'").fetchone()[0] == 120.0


def test_read_releases_transaction_on_exit(tmp_path: Path):
    db = _db(tmp_path)
    with db.read() as conn:
        conn.execute("SELECT 1").fetchone()
    # The connection is rolled back and closed; a writer can commit immediately.
    with db.transaction() as writer:
        writer.execute(
            "INSERT INTO review_items (id, item_key, question, answer, concept, due_at, "
            "interval_days, ease, last_result, source_ref, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "r2", "key2", "q", "a", "c", "2026-12-19T09:00:00",
                1.0, 2.5, "wrong", "run", "2026-12-19T09:00:00", "2026-12-19T09:00:00",
            ),
        )
    with db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_items").fetchone()[0] == 1