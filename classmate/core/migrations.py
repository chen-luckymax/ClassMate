"""SQLite migration ladder.

Rules:
- Migrations only move forward.
- Each version runs atomically in ``BEGIN IMMEDIATE`` and is recorded in
  ``schema_migrations`` + ``PRAGMA user_version``.
- Version 1 adopts the legacy 8-table schema without touching existing rows.
- Version 2 adds the new local-core tables additively.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable

from .clock import now_iso
from .errors import MigrationError, SchemaVersionError


V1_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS videos (
      video_id      TEXT PRIMARY KEY,
      title         TEXT NOT NULL DEFAULT '',
      course        TEXT NOT NULL DEFAULT '',
      episode       INTEGER,
      duration      REAL NOT NULL DEFAULT 0,
      source        TEXT NOT NULL DEFAULT '',
      first_seen_at TEXT NOT NULL,
      last_seen_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sections (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      video_id    TEXT NOT NULL,
      section_key TEXT NOT NULL,
      title       TEXT NOT NULL DEFAULT '',
      start       REAL NOT NULL DEFAULT 0,
      end         REAL NOT NULL DEFAULT 0,
      UNIQUE(video_id, section_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS concepts (
      name       TEXT PRIMARY KEY,
      status     TEXT NOT NULL DEFAULT 'learning',
      strength   REAL NOT NULL DEFAULT 0.5,
      seen_count INTEGER NOT NULL DEFAULT 1,
      first_at   TEXT NOT NULL,
      last_at    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS pitfalls (
      id        INTEGER PRIMARY KEY AUTOINCREMENT,
      error     TEXT NOT NULL,
      cause     TEXT NOT NULL DEFAULT '',
      concept   TEXT NOT NULL DEFAULT '',
      hit_count INTEGER NOT NULL DEFAULT 1,
      first_at  TEXT NOT NULL,
      last_at   TEXT NOT NULL,
      UNIQUE(error, concept)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS submissions (
      id             INTEGER PRIMARY KEY AUTOINCREMENT,
      section_id     INTEGER,
      run_id         TEXT NOT NULL DEFAULT '',
      exercise_key   TEXT NOT NULL DEFAULT '',
      question       TEXT NOT NULL DEFAULT '',
      language       TEXT NOT NULL DEFAULT '',
      code           TEXT NOT NULL DEFAULT '',
      passed         INTEGER NOT NULL DEFAULT 0,
      exec_status    TEXT NOT NULL DEFAULT '',
      verdict        TEXT NOT NULL DEFAULT '',
      stdout         TEXT NOT NULL DEFAULT '',
      stderr         TEXT NOT NULL DEFAULT '',
      feedback       TEXT NOT NULL DEFAULT '',
      error_kind     TEXT NOT NULL DEFAULT '',
      pitfall_synced INTEGER NOT NULL DEFAULT 0,
      created_at     TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS feedback (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      run_id      TEXT NOT NULL DEFAULT '',
      target      TEXT NOT NULL DEFAULT 'note',
      section_key TEXT NOT NULL DEFAULT '',
      quote       TEXT NOT NULL DEFAULT '',
      comment     TEXT NOT NULL DEFAULT '',
      sentiment   TEXT NOT NULL DEFAULT 'neutral',
      dimension   TEXT NOT NULL DEFAULT 'other',
      created_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS style_rules (
      id             INTEGER PRIMARY KEY AUTOINCREMENT,
      rule           TEXT NOT NULL,
      dimension      TEXT NOT NULL DEFAULT 'other',
      scope          TEXT NOT NULL DEFAULT 'global',
      strength       REAL NOT NULL DEFAULT 0.5,
      evidence_count INTEGER NOT NULL DEFAULT 1,
      evidence_ids   TEXT NOT NULL DEFAULT '[]',
      status         TEXT NOT NULL DEFAULT 'pending',
      created_at     TEXT NOT NULL,
      updated_at     TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS events (
      id         INTEGER PRIMARY KEY AUTOINCREMENT,
      kind       TEXT NOT NULL,
      ref_type   TEXT NOT NULL DEFAULT '',
      ref_id     TEXT NOT NULL DEFAULT '',
      payload    TEXT NOT NULL DEFAULT '{}',
      created_at TEXT NOT NULL
    )
    """,
)

V1_INDEXES: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_feedback_dim ON feedback(dimension, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_feedback_run ON feedback(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_rules_active ON style_rules(status, strength DESC)",
    "CREATE INDEX IF NOT EXISTS idx_events_kind ON events(kind, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_concepts_state ON concepts(status)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_exercise ON submissions(exercise_key, id)",
    "CREATE INDEX IF NOT EXISTS idx_submissions_run ON submissions(run_id)",
)

SUBMISSION_ADDED_COLUMNS: dict[str, str] = {
    "run_id": "TEXT NOT NULL DEFAULT ''",
    "exercise_key": "TEXT NOT NULL DEFAULT ''",
    "question": "TEXT NOT NULL DEFAULT ''",
    "exec_status": "TEXT NOT NULL DEFAULT ''",
    "verdict": "TEXT NOT NULL DEFAULT ''",
    "stdout": "TEXT NOT NULL DEFAULT ''",
    "feedback": "TEXT NOT NULL DEFAULT ''",
    "error_kind": "TEXT NOT NULL DEFAULT ''",
    "pitfall_synced": "INTEGER NOT NULL DEFAULT 0",
}

EVENT_ADDED_COLUMNS: dict[str, str] = {
    "type": "TEXT NOT NULL DEFAULT ''",
    "aggregate_type": "TEXT NOT NULL DEFAULT ''",
    "aggregate_id": "TEXT NOT NULL DEFAULT ''",
    "source": "TEXT NOT NULL DEFAULT 'legacy'",
    "schema_version": "INTEGER NOT NULL DEFAULT 1",
    "request_id": "TEXT NOT NULL DEFAULT ''",
}

CONCEPT_ADDED_COLUMNS: dict[str, str] = {
    "source_ref": "TEXT NOT NULL DEFAULT ''",
}

CONCEPT_V5_COLUMNS: dict[str, str] = {
    "mastery": "REAL NOT NULL DEFAULT 0.5",
    "confidence": "REAL NOT NULL DEFAULT 0",
}

PITFALL_ADDED_COLUMNS: dict[str, str] = {
    "source_ref": "TEXT NOT NULL DEFAULT ''",
}

V2_OBJECTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS jobs (
      id               TEXT PRIMARY KEY,
      kind             TEXT NOT NULL,
      status           TEXT NOT NULL DEFAULT 'queued'
                       CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
      idempotency_key  TEXT,
      payload_json     TEXT NOT NULL DEFAULT '{}',
      result_json      TEXT NOT NULL DEFAULT '{}',
      error_json       TEXT NOT NULL DEFAULT '{}',
      progress         REAL NOT NULL DEFAULT 0,
      attempt          INTEGER NOT NULL DEFAULT 0,
      max_attempts     INTEGER NOT NULL DEFAULT 3,
      cancel_requested INTEGER NOT NULL DEFAULT 0,
      worker_id        TEXT NOT NULL DEFAULT '',
      lease_expires_at TEXT,
      created_at       TEXT NOT NULL,
      started_at       TEXT,
      finished_at      TEXT,
      updated_at       TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS job_stages (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
      name        TEXT NOT NULL,
      status      TEXT NOT NULL DEFAULT 'running',
      progress    REAL,
      message     TEXT NOT NULL DEFAULT '',
      error_json  TEXT,
      started_at  TEXT,
      finished_at TEXT,
      created_at  TEXT NOT NULL,
      updated_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS sources (
      id            TEXT PRIMARY KEY,
      source_key    TEXT NOT NULL UNIQUE,
      platform      TEXT NOT NULL DEFAULT '',
      kind          TEXT NOT NULL DEFAULT 'url',
      url           TEXT NOT NULL DEFAULT '',
      title         TEXT NOT NULL DEFAULT '',
      metadata_json TEXT NOT NULL DEFAULT '{}',
      created_at    TEXT NOT NULL,
      updated_at    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS media (
      id            TEXT PRIMARY KEY,
      source_id     TEXT REFERENCES sources(id) ON DELETE SET NULL,
      media_key     TEXT NOT NULL UNIQUE,
      title         TEXT NOT NULL DEFAULT '',
      duration      REAL NOT NULL DEFAULT 0,
      local_path    TEXT NOT NULL DEFAULT '',
      status        TEXT NOT NULL DEFAULT 'ready',
      metadata_json TEXT NOT NULL DEFAULT '{}',
      created_at    TEXT NOT NULL,
      updated_at    TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS courses (
      id          TEXT PRIMARY KEY,
      title       TEXT NOT NULL,
      subtitle    TEXT NOT NULL DEFAULT '',
      cover_path  TEXT NOT NULL DEFAULT '',
      source      TEXT NOT NULL DEFAULT 'legacy',
      created_at  TEXT NOT NULL,
      updated_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS course_episodes (
      id         TEXT PRIMARY KEY,
      course_id  TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
      media_id   TEXT REFERENCES media(id) ON DELETE SET NULL,
      position   INTEGER NOT NULL DEFAULT 0,
      title      TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notes (
      id         TEXT PRIMARY KEY,
      media_id   TEXT NOT NULL REFERENCES media(id) ON DELETE CASCADE,
      run_id     TEXT NOT NULL DEFAULT '',
      version    INTEGER NOT NULL DEFAULT 1,
      path       TEXT NOT NULL DEFAULT '',
      title      TEXT NOT NULL DEFAULT '',
      status     TEXT NOT NULL DEFAULT 'published',
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS learner_profile (
      id         INTEGER PRIMARY KEY CHECK (id = 1),
      data_json  TEXT NOT NULL DEFAULT '{}',
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS learner_prefs (
      key        TEXT PRIMARY KEY,
      value_json TEXT NOT NULL DEFAULT 'null',
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS memory_items (
      id         TEXT PRIMARY KEY,
      kind       TEXT NOT NULL DEFAULT 'fact',
      text       TEXT NOT NULL DEFAULT '',
      source_ref TEXT NOT NULL DEFAULT '',
      enabled    INTEGER NOT NULL DEFAULT 1,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL,
      deleted_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS review_items (
      id           TEXT PRIMARY KEY,
      item_key     TEXT NOT NULL UNIQUE,
      question     TEXT NOT NULL DEFAULT '',
      answer       TEXT NOT NULL DEFAULT '',
      concept      TEXT NOT NULL DEFAULT '',
      due_at       TEXT,
      interval_days REAL NOT NULL DEFAULT 1,
      ease         REAL NOT NULL DEFAULT 2.5,
      last_result  TEXT NOT NULL DEFAULT '',
      source_ref   TEXT NOT NULL DEFAULT '',
      created_at   TEXT NOT NULL,
      updated_at   TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS focus_sessions (
      id          TEXT PRIMARY KEY,
      started_at  TEXT NOT NULL,
      finished_at TEXT,
      minutes     INTEGER NOT NULL DEFAULT 0,
      label       TEXT NOT NULL DEFAULT '',
      source_ref  TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS legacy_imports (
      source_name  TEXT PRIMARY KEY,
      source_hash  TEXT NOT NULL DEFAULT '',
      imported_at  TEXT NOT NULL,
      summary_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_idempotency ON jobs(idempotency_key) "
    "WHERE idempotency_key IS NOT NULL AND idempotency_key <> ''",
    "CREATE INDEX IF NOT EXISTS idx_jobs_status_lease ON jobs(status, lease_expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_jobs_updated ON jobs(updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_job_stages_job ON job_stages(job_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_events_type_id ON events(type, id)",
    "CREATE INDEX IF NOT EXISTS idx_events_aggregate ON events(aggregate_type, aggregate_id)",
    "CREATE INDEX IF NOT EXISTS idx_notes_media ON notes(media_id)",
    "CREATE INDEX IF NOT EXISTS idx_review_due ON review_items(due_at)",
)


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _add_missing_columns(conn: sqlite3.Connection, table: str, additions: dict[str, str]) -> None:
    existing = _columns(conn, table)
    for name, declaration in additions.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {declaration}")


def migration_1(conn: sqlite3.Connection) -> None:
    for statement in V1_TABLES:
        conn.execute(statement)
    _add_missing_columns(conn, "submissions", SUBMISSION_ADDED_COLUMNS)
    for statement in V1_INDEXES:
        conn.execute(statement)


def migration_2(conn: sqlite3.Connection) -> None:
    _add_missing_columns(conn, "events", EVENT_ADDED_COLUMNS)
    conn.execute("UPDATE events SET type = kind WHERE type = ''")
    conn.execute("UPDATE events SET aggregate_type = ref_type WHERE aggregate_type = ''")
    conn.execute("UPDATE events SET aggregate_id = ref_id WHERE aggregate_id = ''")
    for statement in V2_OBJECTS:
        conn.execute(statement)


def migration_3(conn: sqlite3.Connection) -> None:
    # B2 source ownership: remember which learner source owns/created a
    # concept or pitfall row, so legacy imports never delete or overwrite rows
    # owned by another source.
    _add_missing_columns(conn, "concepts", CONCEPT_ADDED_COLUMNS)
    _add_missing_columns(conn, "pitfalls", PITFALL_ADDED_COLUMNS)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_concepts_source ON concepts(source_ref)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pitfalls_source ON pitfalls(source_ref)")


def migration_4(conn: sqlite3.Connection) -> None:
    # One-time backfill for databases that already reached schema v3 before
    # the ownership backfill existed (published migrations stay immutable).
    # Runs before any post-v4 source writes, so it only claims rows from the
    # legacy learner summary that are still unowned.
    row = conn.execute(
        "SELECT summary_json FROM legacy_imports WHERE source_name = 'learner.json'"
    ).fetchone()
    if row is not None:
        try:
            summary = json.loads(row[0] or "{}")
        except (TypeError, ValueError):
            summary = {}
        if isinstance(summary, dict):
            concepts = summary.get("concepts")
            if isinstance(concepts, list):
                for name in concepts:
                    if isinstance(name, str) and name:
                        conn.execute(
                            "UPDATE concepts SET source_ref = 'learner.json' "
                            "WHERE name = ? AND source_ref = ''",
                            (name,),
                        )
            pitfalls = summary.get("pitfalls")
            if isinstance(pitfalls, list):
                for pair in pitfalls:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(x, str) for x in pair):
                        conn.execute(
                            "UPDATE pitfalls SET source_ref = 'learner.json' "
                            "WHERE error = ? AND concept = ? AND source_ref = ''",
                            (pair[0], pair[1]),
                        )


V5_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS mastery_evidence (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      concept     TEXT NOT NULL,
      signal      TEXT NOT NULL,
      score       REAL,
      weight      REAL NOT NULL DEFAULT 1,
      source_ref  TEXT NOT NULL DEFAULT '',
      media_id    TEXT NOT NULL DEFAULT '',
      detail_json TEXT NOT NULL DEFAULT '{}',
      created_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS misconceptions (
      id              TEXT PRIMARY KEY,
      concept         TEXT NOT NULL,
      text            TEXT NOT NULL,
      trigger_example TEXT NOT NULL DEFAULT '',
      status          TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
      source_ref      TEXT NOT NULL DEFAULT '',
      media_id        TEXT NOT NULL DEFAULT '',
      created_at      TEXT NOT NULL,
      updated_at      TEXT NOT NULL,
      resolved_at     TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS concept_edges (
      from_concept TEXT NOT NULL,
      to_concept   TEXT NOT NULL,
      relation     TEXT NOT NULL DEFAULT 'prerequisite',
      weight       REAL NOT NULL DEFAULT 0.5,
      source_ref   TEXT NOT NULL DEFAULT '',
      created_at   TEXT NOT NULL,
      PRIMARY KEY (from_concept, to_concept, relation)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS explanation_prefs (
      key        TEXT PRIMARY KEY,
      value_json TEXT NOT NULL DEFAULT 'null',
      updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS explanations (
      id             TEXT PRIMARY KEY,
      media_id       TEXT NOT NULL DEFAULT '',
      concept        TEXT NOT NULL DEFAULT '',
      question       TEXT NOT NULL,
      playhead       REAL,
      anchors_json   TEXT NOT NULL DEFAULT '[]',
      answer         TEXT NOT NULL,
      citations_json TEXT NOT NULL DEFAULT '[]',
      grounded       INTEGER NOT NULL DEFAULT 0,
      mode           TEXT NOT NULL DEFAULT 'scaffold',
      created_at     TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS transcript_cues (
      id            INTEGER PRIMARY KEY AUTOINCREMENT,
      media_id      TEXT NOT NULL,
      start         REAL NOT NULL,
      end           REAL NOT NULL,
      text          TEXT NOT NULL,
      section_title TEXT NOT NULL DEFAULT '',
      created_at    TEXT NOT NULL,
      UNIQUE (media_id, start, end, text)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_mastery_evidence_concept ON mastery_evidence(concept, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_misconceptions_concept ON misconceptions(concept, status)",
    "CREATE INDEX IF NOT EXISTS idx_explanations_media ON explanations(media_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_transcript_cues_media ON transcript_cues(media_id, start)",
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS transcript_cues_fts USING fts5(
      text,
      content='transcript_cues',
      content_rowid='id',
      tokenize='trigram'
    )
    """,
    """
    CREATE TRIGGER IF NOT EXISTS transcript_cues_ai AFTER INSERT ON transcript_cues BEGIN
      INSERT INTO transcript_cues_fts(rowid, text) VALUES (new.id, new.text);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS transcript_cues_ad AFTER DELETE ON transcript_cues BEGIN
      INSERT INTO transcript_cues_fts(transcript_cues_fts, rowid, text)
      VALUES ('delete', old.id, old.text);
    END
    """,
    """
    CREATE TRIGGER IF NOT EXISTS transcript_cues_au AFTER UPDATE ON transcript_cues BEGIN
      INSERT INTO transcript_cues_fts(transcript_cues_fts, rowid, text)
      VALUES ('delete', old.id, old.text);
      INSERT INTO transcript_cues_fts(rowid, text) VALUES (new.id, new.text);
    END
    """,
)


V6_COLUMNS: dict[str, str] = {
    "level": "TEXT NOT NULL DEFAULT ''",
    "verdict": "TEXT NOT NULL DEFAULT ''",
    "source_kind": "TEXT NOT NULL DEFAULT ''",
    "focus_text": "TEXT NOT NULL DEFAULT ''",
}


def migration_6(conn: sqlite3.Connection) -> None:
    # Focus-flow metadata: explanation depth level, learner verdict, source
    # kind and the focus snippet the question pointed at.
    _add_missing_columns(conn, "explanations", V6_COLUMNS)


V7_REVIEW_ITEM_COLUMNS: dict[str, str] = {
    "starred": "INTEGER NOT NULL DEFAULT 0",
    "needs_work": "INTEGER NOT NULL DEFAULT 0",
    "times_reviewed": "INTEGER NOT NULL DEFAULT 0",
    "correct_count": "INTEGER NOT NULL DEFAULT 0",
    "last_reviewed_at": "TEXT",
    "source_title": "TEXT NOT NULL DEFAULT ''",
}

V7_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS study_sessions (
      id          TEXT PRIMARY KEY,
      source      TEXT NOT NULL DEFAULT '',
      run_id      TEXT NOT NULL DEFAULT '',
      seconds     REAL NOT NULL DEFAULT 0,
      started_at  TEXT NOT NULL,
      ended_at    TEXT,
      dedupe_key  TEXT NOT NULL DEFAULT '',
      meta_json   TEXT NOT NULL DEFAULT '{}',
      created_at  TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS review_answers (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      item_key    TEXT NOT NULL,
      result      TEXT NOT NULL DEFAULT '',
      correct     INTEGER NOT NULL DEFAULT 0,
      source      TEXT NOT NULL DEFAULT 'review',
      detail_json TEXT NOT NULL DEFAULT '{}',
      created_at  TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_study_sessions_started ON study_sessions(started_at)",
    "CREATE INDEX IF NOT EXISTS idx_study_sessions_source ON study_sessions(source, started_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_study_sessions_dedupe ON study_sessions(dedupe_key) "
    "WHERE dedupe_key <> ''",
    "CREATE INDEX IF NOT EXISTS idx_review_answers_item ON review_answers(item_key, id DESC)",
)


def migration_7(conn: sqlite3.Connection) -> None:
    # P6.3: study-time heartbeat sessions, per-item review answer history, and
    # starred / needs_work flags on review items. Additive only: existing
    # review_items rows keep their original columns and values. Old reconstructed
    # databases that predate the review_items table skip the column additions.
    tables = {
        str(row[0])
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if "review_items" in tables:
        _add_missing_columns(conn, "review_items", V7_REVIEW_ITEM_COLUMNS)
    for statement in V7_TABLES:
        conn.execute(statement)


V8_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS chat_messages (
      id         INTEGER PRIMARY KEY AUTOINCREMENT,
      run_id     TEXT NOT NULL DEFAULT '',
      role       TEXT NOT NULL DEFAULT 'assistant',
      content    TEXT NOT NULL DEFAULT '',
      source     TEXT NOT NULL DEFAULT '',
      meta_json  TEXT NOT NULL DEFAULT '{}',
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_run ON chat_messages(run_id, id)",
)


def migration_8(conn: sqlite3.Connection) -> None:
    # Local memory base: shared chat transcript for the web classroom and the
    # desktop pet. Additive only; existing legacy JSON stays readable by the
    # one-time import path, but runtime reads/writes go through SQLite.
    for statement in V8_TABLES:
        conn.execute(statement)


V9_TABLES: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS retell_sessions (
      id                    TEXT PRIMARY KEY,
      run_id                TEXT NOT NULL DEFAULT '',
      concept               TEXT NOT NULL DEFAULT '',
      source_explanation_id TEXT NOT NULL DEFAULT '',
      source_text           TEXT NOT NULL DEFAULT '',
      status                TEXT NOT NULL DEFAULT 'active',
      stage                 INTEGER NOT NULL DEFAULT 0,
      attempts              INTEGER NOT NULL DEFAULT 0,
      question              TEXT NOT NULL DEFAULT '',
      last_feedback         TEXT NOT NULL DEFAULT '',
      last_verdict          TEXT NOT NULL DEFAULT '',
      last_score            INTEGER NOT NULL DEFAULT 0,
      turns_json            TEXT NOT NULL DEFAULT '[]',
      created_at            TEXT NOT NULL,
      updated_at            TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_retell_sessions_run ON retell_sessions(run_id, updated_at DESC)",
)


def migration_9(conn: sqlite3.Connection) -> None:
    # P9 Feynman retelling: one-question-at-a-time sessions with persisted
    # turns and learner evidence. Additive only.
    for statement in V9_TABLES:
        conn.execute(statement)


def migration_5(conn: sqlite3.Connection) -> None:
    # B2 step 4: unified learner evidence + tutor anchors (FTS5 trigram).
    _add_missing_columns(conn, "concepts", CONCEPT_V5_COLUMNS)
    for statement in V5_TABLES:
        conn.execute(statement)
    cols = _columns(conn, "concepts")
    strength_expr = "strength" if "strength" in cols else "0.5"
    seen_expr = "seen_count" if "seen_count" in cols else "1"
    conn.execute(
        f"UPDATE concepts SET mastery = MIN(1.0, MAX(0.0, COALESCE({strength_expr}, 0.5))), "
        f"confidence = MIN(1.0, MAX(0.0, COALESCE({seen_expr}, 1) / 5.0))"
    )


MIGRATIONS: tuple[tuple[int, str, Callable[[sqlite3.Connection], None]], ...] = (
    (1, "legacy_baseline", migration_1),
    (2, "local_core_v2", migration_2),
    (3, "source_ownership_v3", migration_3),
    (4, "source_ownership_backfill_v4", migration_4),
    (5, "learner_tutor_v5", migration_5),
    (6, "explanation_focus_flow_v6", migration_6),
    (7, "study_sessions_review_history_v7", migration_7),
    (8, "chat_memory_v8", migration_8),
    (9, "feynman_retell_v9", migration_9),
)
LATEST_VERSION = MIGRATIONS[-1][0]


def apply_migrations(conn: sqlite3.Connection) -> int:
    """Apply pending migrations on a connection with ``isolation_level=None``.

    Returns the final schema version. Raises ``SchemaVersionError`` when the
    database was written by a newer ClassMate build.
    """
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if current > LATEST_VERSION:
        raise SchemaVersionError(
            f"数据库版本 {current} 高于当前支持的 {LATEST_VERSION}，请升级 ClassMate 后再打开",
            details={"database_version": current, "supported": LATEST_VERSION},
        )

    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
    )
    recorded = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations")}
    # A database touched by an older build might carry user_version without a
    # schema_migrations row; never re-run a version we already know is present.
    if current > 0 and not recorded:
        conn.execute(
            "INSERT OR IGNORE INTO schema_migrations (version, name, applied_at) VALUES (?,?,?)",
            (current, "preexisting", now_iso()),
        )
        recorded.add(current)
        conn.commit()

    for version, name, apply in MIGRATIONS:
        if version <= current or version in recorded:
            continue
        try:
            conn.execute("BEGIN IMMEDIATE")
            apply(conn)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, name, applied_at) VALUES (?,?,?)",
                (version, name, now_iso()),
            )
            conn.execute(f"PRAGMA user_version = {int(version)}")
            conn.commit()
        except Exception as exc:  # pragma: no cover - exercised via deliberate failure test
            try:
                conn.rollback()
            except Exception:
                pass
            if isinstance(exc, SchemaVersionError):
                raise
            raise MigrationError(f"数据库迁移 v{version} 失败：{exc}", details={"version": version}) from exc

    final = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if final < current:
        raise MigrationError("数据库版本意外回退", details={"before": current, "after": final})
    return final