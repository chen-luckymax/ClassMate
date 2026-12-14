"""Local archive: the durable facts behind "it knows me".

Design notes live in docs/ARCHIVE.md. The short version: one SQLite file keeps
what happened (videos, sections, concepts, pitfalls, submissions, feedback) and
what the learner wants (style rules derived from that feedback). Generation reads
a small slice, never the whole history.

Nothing here may break a run: every public method swallows its own errors and
returns an empty/false result, because a missing archive should degrade the note
quality, not fail the pipeline.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .config import Settings


DIMENSIONS = ("layout", "tone", "depth", "focus", "length", "image", "pace", "other")


SCHEMA = """
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS videos (
  video_id      TEXT PRIMARY KEY,
  title         TEXT NOT NULL DEFAULT '',
  course        TEXT NOT NULL DEFAULT '',
  episode       INTEGER,
  duration      REAL NOT NULL DEFAULT 0,
  source        TEXT NOT NULL DEFAULT '',
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sections (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  video_id    TEXT NOT NULL,
  section_key TEXT NOT NULL,
  title       TEXT NOT NULL DEFAULT '',
  start       REAL NOT NULL DEFAULT 0,
  end         REAL NOT NULL DEFAULT 0,
  UNIQUE(video_id, section_key)
);

CREATE TABLE IF NOT EXISTS concepts (
  name       TEXT PRIMARY KEY,
  status     TEXT NOT NULL DEFAULT 'learning',
  strength   REAL NOT NULL DEFAULT 0.5,
  seen_count INTEGER NOT NULL DEFAULT 1,
  first_at   TEXT NOT NULL,
  last_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pitfalls (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  error     TEXT NOT NULL,
  cause     TEXT NOT NULL DEFAULT '',
  concept   TEXT NOT NULL DEFAULT '',
  hit_count INTEGER NOT NULL DEFAULT 1,
  first_at  TEXT NOT NULL,
  last_at   TEXT NOT NULL,
  UNIQUE(error, concept)
);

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
);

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
);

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
);

CREATE TABLE IF NOT EXISTS events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,
  ref_type   TEXT NOT NULL DEFAULT '',
  ref_id     TEXT NOT NULL DEFAULT '',
  payload    TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_dim   ON feedback(dimension, created_at);
CREATE INDEX IF NOT EXISTS idx_feedback_run   ON feedback(run_id);
CREATE INDEX IF NOT EXISTS idx_rules_active   ON style_rules(status, strength DESC);
CREATE INDEX IF NOT EXISTS idx_events_kind    ON events(kind, created_at);
CREATE INDEX IF NOT EXISTS idx_concepts_state ON concepts(status);
"""


# Columns added after the first release. ``CREATE TABLE IF NOT EXISTS`` does not
# alter an existing database, so each missing column is added explicitly. All
# additions are nullable-or-defaulted: migration never rewrites old rows.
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


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Archive:
    def __init__(self, settings: Settings, path: str | Path | None = None):
        self.settings = settings
        self.path = Path(path) if path else settings.data_dir / "classmate.db"
        self._conn: sqlite3.Connection | None = None
        self._broken = False

    # ---- lifecycle -------------------------------------------------------

    def _connect(self) -> sqlite3.Connection | None:
        if self._conn is not None:
            return self._conn
        if self._broken:
            return None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.path), timeout=5.0)
            conn.row_factory = sqlite3.Row
            conn.executescript(SCHEMA)
            self._migrate(conn)
            conn.commit()
            self._conn = conn
            return conn
        except Exception:
            self._broken = True
            return None

    def _migrate(self, conn: sqlite3.Connection) -> None:
        """Add columns introduced after v0.4 without touching existing rows."""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(submissions)")}
        for name, declaration in SUBMISSION_ADDED_COLUMNS.items():
            if name not in columns:
                # Names/declarations come from the hard-coded map above, never user input.
                conn.execute(f"ALTER TABLE submissions ADD COLUMN {name} {declaration}")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_submissions_exercise ON submissions(exercise_key, id)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_submissions_run ON submissions(run_id)")

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def __enter__(self) -> "Archive":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def available(self) -> bool:
        return self._connect() is not None

    def _execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor | None:
        conn = self._connect()
        if conn is None:
            return None
        try:
            cur = conn.execute(sql, tuple(params))
            conn.commit()
            return cur
        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            return None

    def _query(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def _event(self, kind: str, ref_type: str, ref_id: str, payload: dict[str, Any]) -> None:
        self._execute(
            "INSERT INTO events (kind, ref_type, ref_id, payload, created_at) VALUES (?,?,?,?,?)",
            (kind, ref_type, str(ref_id), json.dumps(payload, ensure_ascii=False), _now()),
        )

    # ---- facts -----------------------------------------------------------

    def record_video(
        self,
        video_id: str,
        title: str = "",
        course: str = "",
        episode: int | None = None,
        duration: float = 0.0,
        source: str = "",
    ) -> None:
        if not video_id:
            return
        now = _now()
        self._execute(
            """
            INSERT INTO videos (video_id, title, course, episode, duration, source, first_seen_at, last_seen_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(video_id) DO UPDATE SET
              title=excluded.title,
              course=excluded.course,
              episode=excluded.episode,
              duration=excluded.duration,
              source=excluded.source,
              last_seen_at=excluded.last_seen_at
            """,
            (video_id, title, course, episode, float(duration or 0), source, now, now),
        )
        self._event("video_seen", "video", video_id, {"title": title, "course": course})

    def record_sections(self, video_id: str, sections: Iterable[dict[str, Any]]) -> None:
        if not video_id:
            return
        for sec in sections:
            key = str(sec.get("section_key") or sec.get("id") or "")
            if not key:
                continue
            self._execute(
                """
                INSERT INTO sections (video_id, section_key, title, start, end)
                VALUES (?,?,?,?,?)
                ON CONFLICT(video_id, section_key) DO UPDATE SET
                  title=excluded.title, start=excluded.start, end=excluded.end
                """,
                (video_id, key, str(sec.get("title") or ""), float(sec.get("start") or 0), float(sec.get("end") or 0)),
            )

    def add_feedback(
        self,
        *,
        run_id: str = "",
        target: str = "note",
        section_key: str = "",
        quote: str = "",
        comment: str = "",
        sentiment: str = "dislike",
        dimension: str = "other",
    ) -> int:
        dimension = dimension if dimension in DIMENSIONS else "other"
        sentiment = sentiment if sentiment in {"like", "dislike", "neutral"} else "neutral"
        cur = self._execute(
            """
            INSERT INTO feedback (run_id, target, section_key, quote, comment, sentiment, dimension, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (run_id, target, section_key, quote.strip(), comment.strip(), sentiment, dimension, _now()),
        )
        feedback_id = int(cur.lastrowid) if cur is not None and cur.lastrowid else 0
        if feedback_id:
            self._event("feedback", "feedback", str(feedback_id), {"dimension": dimension, "comment": comment[:200]})
        return feedback_id

    def feedback_by_id(self, ids: Iterable[int]) -> list[dict[str, Any]]:
        ids = [int(i) for i in ids if str(i).isdigit() or isinstance(i, int)]
        if not ids:
            return []
        marks = ",".join("?" for _ in ids)
        return self._query(f"SELECT * FROM feedback WHERE id IN ({marks}) ORDER BY id", ids)

    def upsert_concept(self, name: str, status: str = "learning", delta: float = 0.0) -> None:
        name = (name or "").strip()
        if not name:
            return
        status = status if status in {"learning", "learned", "confused"} else "learning"
        now = _now()
        existing = self._query("SELECT name FROM concepts WHERE name = ?", (name,))
        if existing:
            self._execute(
                """
                UPDATE concepts SET
                  status = ?, strength = MAX(0.0, MIN(1.0, strength + ?)),
                  seen_count = seen_count + 1, last_at = ?
                WHERE name = ?
                """,
                (status, float(delta), now, name),
            )
        else:
            self._execute(
                "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at) VALUES (?,?,?,?,?,?)",
                (name, status, max(0.0, min(1.0, 0.5 + float(delta))), 1, now, now),
            )
        self._event("concept", "concept", name, {"status": status})

    def add_pitfall(self, error: str, cause: str = "", concept: str = "") -> None:
        error = (error or "").strip()
        if not error:
            return
        now = _now()
        row = self._query("SELECT id FROM pitfalls WHERE error = ? AND concept = ?", (error, concept))
        if row:
            self._execute(
                "UPDATE pitfalls SET hit_count = hit_count + 1, last_at = ?, cause = COALESCE(NULLIF(?,''), cause) WHERE id = ?",
                (now, cause.strip(), row[0]["id"]),
            )
        else:
            self._execute(
                "INSERT INTO pitfalls (error, cause, concept, hit_count, first_at, last_at) VALUES (?,?,?,?,?,?)",
                (error, cause.strip(), concept, 1, now, now),
            )
        self._event("pitfall", "pitfall", error[:80], {"concept": concept})

    def add_submission(
        self,
        *,
        section_id: int | None = None,
        language: str = "",
        code: str = "",
        passed: bool = False,
        stderr: str = "",
        run_id: str = "",
        exercise_key: str = "",
        question: str = "",
        stdout: str = "",
        exec_status: str = "",
        verdict: str = "",
        feedback: str = "",
        error_kind: str = "",
        pitfall_synced: bool = False,
    ) -> int:
        cur = self._execute(
            """
            INSERT INTO submissions (
              section_id, run_id, exercise_key, question, language, code, passed,
              exec_status, verdict, stdout, stderr, feedback, error_kind,
              pitfall_synced, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                section_id,
                run_id,
                exercise_key,
                question[:4000],
                language,
                code,
                1 if passed else 0,
                exec_status,
                verdict,
                stdout[:4000],
                stderr[:4000],
                feedback[:2000],
                error_kind[:200],
                1 if pitfall_synced else 0,
                _now(),
            ),
        )
        sid = int(cur.lastrowid) if cur is not None and cur.lastrowid else 0
        if sid:
            self._event(
                "submission",
                "submission",
                str(sid),
                {"passed": passed, "language": language, "verdict": verdict, "exercise_key": exercise_key},
            )
        return sid

    def submissions_for_exercise(self, exercise_key: str, limit: int = 20) -> list[dict[str, Any]]:
        """Submission history for one stable exercise (newest first)."""
        exercise_key = (exercise_key or "").strip()
        if not exercise_key:
            return []
        return self._query(
            "SELECT * FROM submissions WHERE exercise_key = ? ORDER BY id DESC LIMIT ?",
            (exercise_key, max(1, min(100, int(limit)))),
        )

    def recent_submissions(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._query(
            "SELECT * FROM submissions ORDER BY id DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        )

    # ---- style rules -----------------------------------------------------

    def add_rule(
        self,
        rule: str,
        *,
        dimension: str = "other",
        scope: str = "global",
        strength: float = 0.5,
        evidence_ids: Iterable[int] = (),
        status: str = "pending",
    ) -> int:
        rule = (rule or "").strip()
        if not rule:
            return 0
        dimension = dimension if dimension in DIMENSIONS else "other"
        status = status if status in {"pending", "active", "retired"} else "pending"
        ids = [int(i) for i in evidence_ids if str(i).isdigit()]
        now = _now()
        # A contradicting rule in the same dimension steps aside instead of fighting it.
        if status == "active":
            self._execute(
                "UPDATE style_rules SET strength = MAX(0.0, strength - 0.2), updated_at = ? WHERE dimension = ? AND scope = ? AND status = 'active'",
                (now, dimension, scope),
            )
        cur = self._execute(
            """
            INSERT INTO style_rules (rule, dimension, scope, strength, evidence_count, evidence_ids, status, created_at, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (rule, dimension, scope, max(0.0, min(1.0, float(strength))), max(1, len(ids)), json.dumps(ids), status, now, now),
        )
        rid = int(cur.lastrowid) if cur is not None and cur.lastrowid else 0
        if rid:
            self._event("rule", "rule", str(rid), {"rule": rule, "status": status})
        return rid

    def set_rule_status(self, rule_id: int, status: str) -> bool:
        if status not in {"pending", "active", "retired"}:
            return False
        cur = self._execute("UPDATE style_rules SET status = ?, updated_at = ? WHERE id = ?", (status, _now(), int(rule_id)))
        return cur is not None and cur.rowcount > 0

    def all_rules(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            return self._query("SELECT * FROM style_rules WHERE status = ? ORDER BY strength DESC, id", (status,))
        return self._query("SELECT * FROM style_rules ORDER BY status, strength DESC, id")

    def active_rules(self, scope: str = "global", limit: int = 6) -> list[dict[str, Any]]:
        rows = self._query(
            """
            SELECT * FROM style_rules
            WHERE status = 'active' AND (scope = 'global' OR scope = ?)
            ORDER BY strength DESC, evidence_count DESC, updated_at DESC
            LIMIT ?
            """,
            (scope, max(1, int(limit))),
        )
        for row in rows:
            try:
                row["evidence_ids"] = json.loads(row.get("evidence_ids") or "[]")
            except Exception:
                row["evidence_ids"] = []
        return rows

    # ---- read side -------------------------------------------------------

    def related_concepts(self, names: Iterable[str], limit: int = 6) -> list[dict[str, Any]]:
        names = [n.strip() for n in names if str(n).strip()]
        if not names:
            return self._query("SELECT * FROM concepts ORDER BY last_at DESC LIMIT ?", (max(1, limit),))
        marks = ",".join("?" for _ in names)
        rows = self._query(
            f"SELECT * FROM concepts WHERE name IN ({marks}) ORDER BY last_at DESC LIMIT ?",
            list(names) + [max(1, limit)],
        )
        if len(rows) < limit:
            rows += self._query(
                f"SELECT * FROM concepts WHERE name NOT IN ({marks}) ORDER BY last_at DESC LIMIT ?",
                list(names) + [max(1, limit - len(rows))],
            )
        return rows

    def related_pitfalls(self, text: str = "", limit: int = 4) -> list[dict[str, Any]]:
        text = (text or "").strip()
        if not text:
            return self._query("SELECT * FROM pitfalls ORDER BY hit_count DESC, last_at DESC LIMIT ?", (max(1, limit),))
        like = f"%{text[:40]}%"
        rows = self._query(
            "SELECT * FROM pitfalls WHERE error LIKE ? OR concept LIKE ? OR cause LIKE ? ORDER BY hit_count DESC LIMIT ?",
            (like, like, like, max(1, limit)),
        )
        if len(rows) < limit:
            rows += self._query(
                "SELECT * FROM pitfalls WHERE id NOT IN (%s) ORDER BY hit_count DESC, last_at DESC LIMIT ?" % (",".join(str(r["id"]) for r in rows) or "0"),
                (max(1, limit - len(rows)),),
            )
        return rows

    def recent_feedback(self, limit: int = 5, sentiment: str = "dislike") -> list[dict[str, Any]]:
        return self._query(
            "SELECT * FROM feedback WHERE sentiment = ? ORDER BY created_at DESC, id DESC LIMIT ?",
            (sentiment, max(1, limit)),
        )

    def context_for_section(
        self,
        video_id: str = "",
        section_key: str = "",
        concepts: Iterable[str] = (),
        scope: str = "global",
    ) -> dict[str, Any]:
        """The slice generation is allowed to see. Keep it small on purpose."""
        return {
            "concepts": self.related_concepts(concepts, limit=6),
            "pitfalls": self.related_pitfalls(" ".join(str(c) for c in concepts), limit=4),
            "rules": self.active_rules(scope=scope, limit=6),
            "recent_feedback": self.recent_feedback(limit=5),
            "video_id": video_id,
            "section_key": section_key,
        }

    def style_digest(self) -> dict[str, Any]:
        """What the system believes about this learner, readable by a human."""
        return {
            "active": self.all_rules("active"),
            "pending": self.all_rules("pending"),
            "concepts_confused": self._query("SELECT name, strength FROM concepts WHERE status = 'confused' ORDER BY last_at DESC LIMIT 10"),
            "pitfalls_top": self._query("SELECT error, cause, hit_count FROM pitfalls ORDER BY hit_count DESC LIMIT 5"),
            "feedback_count": (self._query("SELECT COUNT(*) AS n FROM feedback") or [{"n": 0}])[0]["n"],
        }


def render_teaching_context(ctx: dict[str, Any], *, placeholder: bool = True) -> str:
    """Flatten the slice into the few lines that go into the teacher prompt.

    `placeholder` is for the human-facing panel. Generation passes False so that
    an empty archive leaves the prompt byte-identical to a run without one.
    """
    lines: list[str] = []

    concepts = ctx.get("concepts") or []
    if concepts:
        names = "、".join(f"{c['name']}（{c['status']}）" for c in concepts[:6])
        lines.append(f"学生已接触的概念：{names}")

    pitfalls = ctx.get("pitfalls") or []
    if pitfalls:
        items = "；".join(f"{p['error']}（{p.get('cause') or '原因未记'}，踩过 {p['hit_count']} 次）" for p in pitfalls[:4])
        lines.append(f"学生踩过的坑：{items}")

    rules = ctx.get("rules") or []
    if rules:
        lines.append("这个学生要的笔记风格（来自他自己的反馈，必须遵守）：")
        for i, rule in enumerate(rules[:6], 1):
            lines.append(f"  {i}. {rule['rule']}")

    recent = ctx.get("recent_feedback") or []
    if recent:
        notes = [f"「{r.get('quote') or '整篇'}」→ {r.get('comment')}" for r in recent[:3] if r.get("comment")]
        if notes:
            lines.append("最近的修改意见（这次别再犯）：" + " | ".join(notes))

    if lines:
        return "\n".join(lines)
    return "（还没有积累到可用的学习档案，按默认风格写。）" if placeholder else ""


def teaching_context(archive: "Archive", learner: dict[str, Any], hints: Iterable[str] = ()) -> str:
    """The style slice that *every* generation path has to see.

    It used to live inside Orchestrator, so the live-capture path and the
    repair round simply did not have it and silently fell back to defaults.
    One function, one scope rule, no path can quietly skip it again.
    """
    course = str((learner.get("current_course") or {}).get("name") or "").strip()
    scope = f"course:{course}" if course else "global"
    try:
        ctx = archive.context_for_section(concepts=hints, scope=scope)
    except Exception:
        return ""
    return render_teaching_context(ctx, placeholder=False)
