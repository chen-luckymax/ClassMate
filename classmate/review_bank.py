"""Persistent review-bank helpers for P6.3: answer history, flags and upserts.

These functions operate on an already-open ``sqlite3.Connection`` inside the
caller's transaction; they never commit themselves. The web review service
(``classmate.review.service``) owns orchestration, while this module keeps the
row-level SQL in one place so the desktop pet's legacy queue
(``classmate.pet_review``) stays untouched.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from .core import now_iso

MAX_ITEM_KEY = 160
RECENT_ATTEMPTS = 5


def rev_id(key: str) -> str:
    return f"rev_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def record_answer(
    conn: sqlite3.Connection,
    *,
    item_key: str,
    result: str,
    correct: bool,
    source: str = "review",
    detail: dict[str, Any] | None = None,
    now_text: str | None = None,
) -> None:
    """Append one review attempt to the answer history (append-only)."""
    now_text = now_text or now_iso()
    conn.execute(
        "INSERT INTO review_answers (item_key, result, correct, source, detail_json, created_at) "
        "VALUES (?,?,?,?,?,?)",
        (
            item_key,
            result,
            1 if correct else 0,
            source,
            json.dumps(detail or {}, ensure_ascii=False),
            now_text,
        ),
    )


def recent_attempts(conn: sqlite3.Connection, item_key: str, limit: int = RECENT_ATTEMPTS) -> list[dict[str, str]]:
    rows = conn.execute(
        "SELECT result, created_at FROM review_answers WHERE item_key = ? "
        "ORDER BY id DESC LIMIT ?",
        (item_key, max(1, min(int(limit), 20))),
    ).fetchall()
    return [{"at": str(row["created_at"]), "result": str(row["result"])} for row in reversed(rows)]


def apply_flag(
    conn: sqlite3.Connection,
    item_key: str,
    *,
    starred: bool | None,
    needs_work: bool | None,
) -> int:
    """Update starred / needs_work flags; returns affected row count (0 = 404)."""
    sets: list[str] = []
    set_params: list[Any] = []
    if starred is not None:
        sets.append("starred = ?")
        set_params.append(1 if starred else 0)
    if needs_work is not None:
        sets.append("needs_work = ?")
        set_params.append(1 if needs_work else 0)
    if not sets:
        row = conn.execute("SELECT 1 FROM review_items WHERE item_key = ?", (item_key,)).fetchone()
        return 1 if row is not None else 0
    cur = conn.execute(
        f"UPDATE review_items SET {', '.join(sets)}, updated_at = ? WHERE item_key = ?",
        [*set_params, now_iso(), item_key],
    )
    return int(cur.rowcount or 0)


def upsert_quiz_item(
    conn: sqlite3.Connection,
    *,
    item_key: str,
    question: str,
    answer: str,
    concept: str,
    source_ref: str,
    source_title: str,
    now_text: str,
    needs_work: bool = True,
) -> None:
    """Insert a quiz-origin wrong-answer item if it is not already banked."""
    conn.execute(
        "INSERT OR IGNORE INTO review_items "
        "(id, item_key, question, answer, concept, due_at, interval_days, ease, last_result, "
        "source_ref, source_title, needs_work, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            rev_id(item_key),
            item_key,
            question[:1000],
            answer[:1000],
            concept[:80],
            now_text,
            1.0,
            2.5,
            "wrong",
            source_ref[:160],
            source_title[:200],
            1 if needs_work else 0,
            now_text,
            now_text,
        ),
    )


def bump_after_attempt(
    conn: sqlite3.Connection,
    *,
    item_key: str,
    correct: bool,
    now_text: str,
    forgot: bool,
) -> None:
    """Increment counters and stamp last-reviewed after an attempt."""
    conn.execute(
        "UPDATE review_items SET times_reviewed = times_reviewed + 1, "
        "correct_count = correct_count + ?, last_reviewed_at = ?, "
        "needs_work = CASE WHEN ? THEN 1 ELSE needs_work END, updated_at = ? "
        "WHERE item_key = ?",
        (1 if correct else 0, now_text, 1 if forgot else 0, now_text, item_key),
    )
