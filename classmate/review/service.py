"""Review overview and spaced-repetition writes (DB-backed)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from ..core import ConflictError, Database, NotFoundError, ValidationError, append_event, now_iso
from ..desktop_runs import load_runs
from ..exercises import question_for_display
from ..learner import LearnerRepository
from ..learner.concepts import clean_concept_name, is_clean_concept
from ..pet_review import build_review_queue
from ..study_stats import aggregate, focus_minutes_by_date, study_rows_window
from .. import review_bank as bank
from .srs import classify_stage, days_until, finite_float, schedule_attempt

_GENERIC_CONCEPTS = {"", "错题练习", "练习题"}
_ATTEMPT_RESULTS = {"remembered", "forgot"}


def _clean_key(value: Any, name: str = "item_key", *, limit: int = 160) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{name} 必须是字符串")
    key = value.strip()
    if not key:
        raise ValidationError(f"{name} 不能为空")
    if len(key) > limit:
        raise ValidationError(f"{name} 太长（最多 {limit} 字）")
    if any(ord(ch) < 32 for ch in key):
        raise ValidationError(f"{name} 含非法控制字符")
    return key


def _rev_id(key: str) -> str:
    return f"rev_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def runs_index(settings: Any) -> dict[str, dict[str, str]]:
    """Map run_id -> {title, href} for runs that can be reopened in class."""
    try:
        runs = load_runs(settings)
    except Exception:
        return {}
    index: dict[str, dict[str, str]] = {}
    for run in runs:
        run_id = str(run.get("run_id") or "").strip()
        if not run_id:
            continue
        index[run_id] = {
            "title": str(run.get("title") or run_id),
            "href": f"/classroom?run={run_id}",
        }
    return index


def _source_fields(run_id: str, runs: dict[str, dict[str, str]]) -> dict[str, str]:
    info = runs.get(run_id or "")
    return {
        "source_run_id": run_id if info else "",
        "source_href": info["href"] if info else "",
        "source_title": info["title"] if info else "",
    }


def _item_payload(
    row: Any,
    runs: dict[str, dict[str, str]],
    now: datetime,
    *,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    data = dict(row)
    result = str(data.get("last_result") or "wrong")
    due_at = data.get("due_at")
    source = _source_fields(str(data.get("source_ref") or ""), runs)
    stored_title = str(data.get("source_title") or "")
    if stored_title and not source["source_title"]:
        source["source_title"] = stored_title
    due_value = str(due_at) if due_at else None
    item_key = str(data.get("item_key") or "")
    starred = bool(data.get("starred") or 0)
    needs_work = bool(data.get("needs_work") or 0)
    last_reviewed = data.get("last_reviewed_at")
    recent = bank.recent_attempts(conn, item_key) if conn is not None and item_key else []
    return {
        "item_key": item_key,
        "question": str(data.get("question") or ""),
        "answer": str(data.get("answer") or ""),
        "concept": clean_concept_name(str(data.get("concept") or "")),
        "due_at": due_value,
        "interval_days": finite_float(data.get("interval_days"), 1.0),
        "ease": finite_float(data.get("ease"), 2.5),
        "last_result": result,
        "stage": classify_stage(result, due_at, now=now),
        "due_in_days": days_until(due_at, now=now) if result != "mastered" else 0,
        "source_ref": str(data.get("source_ref") or ""),
        **source,
        "times_reviewed": int(data.get("times_reviewed") or 0),
        "correct_count": int(data.get("correct_count") or 0),
        "last_reviewed_at": str(last_reviewed) if last_reviewed else None,
        "next_due_at": due_value,
        "starred": starred,
        "needs_work": needs_work,
        "recent_attempts": recent,
        "created_at": str(data.get("created_at") or ""),
        "updated_at": str(data.get("updated_at") or ""),
    }


def _submission_queue(conn: sqlite3.Connection) -> list[Any]:
    """Active wrong submissions as a review queue (read-only projection)."""
    rows = conn.execute(
        "SELECT id, run_id, exercise_key, question, feedback, verdict, passed, created_at "
        "FROM submissions ORDER BY id ASC LIMIT 5000"
    ).fetchall()
    if not rows:
        return []
    return [item for item in build_review_queue([dict(row) for row in rows]) if item.exercise_key and len(item.exercise_key) <= 160]


def _virtual_item(item: Any, now_text: str) -> dict[str, Any]:
    return {
        "item_key": str(item.exercise_key),
        "question": question_for_display(str(item.question or "")),
        "answer": str(item.last_feedback or ""),
        "concept": "",
        "due_at": now_text,
        "interval_days": 1.0,
        "ease": 2.5,
        "last_result": "wrong",
        "source_ref": str(item.run_id or ""),
        "created_at": str(item.last_at or now_text),
        "updated_at": now_text,
    }


def _virtual_items(conn: sqlite3.Connection, now_text: str) -> list[dict[str, Any]]:
    existing = {
        str(row["item_key"])
        for row in conn.execute("SELECT item_key FROM review_items").fetchall()
    }
    return [
        _virtual_item(item, now_text)
        for item in _submission_queue(conn)
        if str(item.exercise_key) not in existing
    ]


def _ensure_review_row(conn: sqlite3.Connection, item_key: str, now_text: str) -> Any:
    row = conn.execute("SELECT * FROM review_items WHERE item_key = ?", (item_key,)).fetchone()
    if row is not None:
        return row
    for item in _submission_queue(conn):
        if str(item.exercise_key) != item_key:
            continue
        data = _virtual_item(item, now_text)
        conn.execute(
            "INSERT OR IGNORE INTO review_items "
            "(id, item_key, question, answer, concept, due_at, interval_days, ease, last_result, "
            "source_ref, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _rev_id(item_key), data["item_key"], data["question"], data["answer"], data["concept"],
                data["due_at"], data["interval_days"], data["ease"], data["last_result"],
                data["source_ref"], data["created_at"], data["updated_at"],
            ),
        )
        row = conn.execute("SELECT * FROM review_items WHERE item_key = ?", (item_key,)).fetchone()
        if row is not None:
            return row
    raise NotFoundError("找不到这道错题", details={"item_key": item_key})


def _list_items(conn: sqlite3.Connection, limit: int, now_text: str) -> list[Any]:
    return conn.execute(
        "SELECT * FROM review_items WHERE last_result != 'mastered' "
        "ORDER BY CASE WHEN due_at IS NULL OR due_at = '' OR due_at <= ? THEN 0 ELSE 1 END, "
        "COALESCE(due_at, '') ASC, updated_at DESC LIMIT ?",
        (now_text, limit),
    ).fetchall()


def _list_mastered(conn: sqlite3.Connection, limit: int) -> list[Any]:
    return conn.execute(
        "SELECT * FROM review_items WHERE last_result = 'mastered' "
        "ORDER BY updated_at DESC, rowid DESC LIMIT ?",
        (limit,),
    ).fetchall()


def _review_stats(conn: sqlite3.Connection, now_text: str) -> dict[str, int]:
    pending = int(conn.execute("SELECT COUNT(*) FROM review_items WHERE last_result != 'mastered'").fetchone()[0] or 0)
    due = int(
        conn.execute(
            "SELECT COUNT(*) FROM review_items WHERE last_result != 'mastered' "
            "AND (due_at IS NULL OR due_at = '' OR due_at <= ?)",
            (now_text,),
        ).fetchone()[0]
        or 0
    )
    mastered = int(conn.execute("SELECT COUNT(*) FROM review_items WHERE last_result = 'mastered'").fetchone()[0] or 0)
    starred = int(
        conn.execute(
            "SELECT COUNT(*) FROM review_items WHERE last_result != 'mastered' AND starred = 1"
        ).fetchone()[0]
        or 0
    )
    needs_work = int(
        conn.execute(
            "SELECT COUNT(*) FROM review_items WHERE last_result != 'mastered' AND needs_work = 1"
        ).fetchone()[0]
        or 0
    )
    return {
        "pending": pending,
        "due": due,
        "scheduled": max(0, pending - due),
        "mastered": mastered,
        "starred": starred,
        "needs_work": needs_work,
    }


def _answered_today(conn: sqlite3.Connection, today: str) -> tuple[int, int]:
    rows = conn.execute(
        "SELECT payload FROM events WHERE kind = 'review.answered' AND substr(created_at, 1, 10) = ?",
        (today,),
    ).fetchall()
    answered = len(rows)
    correct = 0
    for row in rows:
        try:
            payload = json.loads(row["payload"] or "{}")
        except (TypeError, ValueError):
            continue
        if isinstance(payload, dict) and payload.get("correct") is True:
            correct += 1
    return answered, correct


def focus_stats(conn: sqlite3.Connection, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    today = now.date()
    start = today - timedelta(days=6)
    start_text = start.isoformat()
    today_text = today.isoformat()
    focus_by_date = focus_minutes_by_date(conn, start_text, today_text)
    study = study_rows_window(conn, start_text, today_text)
    focus_dates = {
        str(row[0])
        for row in conn.execute(
            "SELECT DISTINCT substr(finished_at, 1, 10) AS d FROM focus_sessions "
            "WHERE label = 'focus' AND finished_at IS NOT NULL AND substr(finished_at, 1, 10) <= ?",
            (today_text,),
        ).fetchall()
    }
    return aggregate(now=now, focus_by_date=focus_by_date, study_rows=study, active_dates=focus_dates)


def _media_href(media_id: str, runs: dict[str, dict[str, str]]) -> str:
    info = runs.get(media_id or "")
    return info["href"] if info else ""


def _weak_concepts(conn: sqlite3.Connection, runs: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    open_rows = conn.execute(
        "SELECT concept, COUNT(*) AS n, MAX(media_id) AS media_id FROM misconceptions "
        "WHERE status = 'open' GROUP BY concept"
    ).fetchall()
    open_counts = {str(row["concept"]): int(row["n"] or 0) for row in open_rows}
    media_by_concept = {str(row["concept"]): str(row["media_id"] or "") for row in open_rows}
    for row in conn.execute(
        "SELECT concept, media_id FROM mastery_evidence WHERE media_id <> '' ORDER BY id DESC LIMIT 500"
    ).fetchall():
        media_by_concept.setdefault(str(row["concept"]), str(row["media_id"] or ""))

    # 已练证据：小测 / 练习 / 复盘作答写入过 mastery_evidence 或 review_items。
    practiced = {
        str(row["concept"])
        for row in conn.execute(
            "SELECT DISTINCT concept FROM mastery_evidence WHERE concept <> ''"
        ).fetchall()
    }
    reviewed = {
        str(row["concept"])
        for row in conn.execute(
            "SELECT DISTINCT concept FROM review_items "
            "WHERE concept <> '' AND (last_result <> 'mastered' OR needs_work = 1)"
        ).fetchall()
    }

    concepts = conn.execute(
        "SELECT name, status, mastery, confidence, seen_count, last_at FROM concepts "
        "ORDER BY COALESCE(mastery, 0) ASC, last_at DESC LIMIT 50"
    ).fetchall()
    out: list[dict[str, Any]] = []
    for row in concepts:
        name = str(row["name"] or "")
        if not name or not is_clean_concept(name):
            continue
        mastery = finite_float(row["mastery"], 0.0)
        seen = int(row["seen_count"] or 0)
        open_count = open_counts.get(name, 0)

        # 证据来源：复盘答错过 / 小测练习作答过 / 标记过没懂 / 至少见过一次。
        evidence: list[str] = []
        if name in reviewed:
            evidence.append("review")
        if name in practiced:
            evidence.append("quiz")
        if open_count > 0:
            evidence.append("marked")
        if seen > 0:
            evidence.append("seen")

        # 从未接触、也没有任何作答 / 误解记录的概念不算薄弱点。
        if not evidence:
            continue
        # 掌握度已经较高且没有未解误解的，不再列为薄弱——哪怕练过/复盘过，
        # 已经掌握 70% 以上还挂着「还没掌握牢」会让用户困惑。
        if mastery >= 0.7 and open_count == 0:
            continue

        out.append(
            {
                "name": name,
                "mastery": round(mastery, 4),
                "confidence": round(finite_float(row["confidence"], 0.0), 4),
                "seen_count": seen,
                "status": str(row["status"] or ""),
                "last_at": str(row["last_at"] or ""),
                "open_misconceptions": open_count,
                "evidence": evidence,
                "source_href": _media_href(media_by_concept.get(name, ""), runs),
            }
        )
        if len(out) >= 8:
            break
    return out


def _misconceptions(conn: sqlite3.Connection, runs: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, concept, text, trigger_example, status, media_id, updated_at FROM misconceptions "
        "WHERE status = 'open' ORDER BY updated_at DESC, rowid DESC LIMIT 8"
    ).fetchall()
    return [
        {
            "id": str(row["id"] or ""),
            "concept": str(row["concept"] or ""),
            "text": str(row["text"] or ""),
            "trigger_example": str(row["trigger_example"] or ""),
            "media_id": str(row["media_id"] or ""),
            "updated_at": str(row["updated_at"] or ""),
            "source_href": _media_href(str(row["media_id"] or ""), runs),
        }
        for row in rows
        if is_clean_concept(str(row["concept"] or ""))
    ]


def _pending_sort_key(item: dict[str, Any]) -> tuple[int, str]:
    return (0 if item.get("stage") == "due" else 1, str(item.get("due_at") or ""))


class ReviewService:
    """Single write/read service for the review space."""

    def __init__(self, db: Database, settings: Any = None):
        self.db = db
        self.settings = settings

    def overview(self, *, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        now_text = now.isoformat(timespec="seconds")
        runs = runs_index(self.settings) if self.settings is not None else {}
        with self.db.read() as conn:
            pending_rows = _list_items(conn, 200, now_text)
            virtual_rows = _virtual_items(conn, now_text)
            mastered_rows = _list_mastered(conn, 200)
            review_stats = _review_stats(conn, now_text)
            answered, correct = _answered_today(conn, now.date().isoformat())
            focus = focus_stats(conn, now)
            weak = _weak_concepts(conn, runs)
            misconceptions = _misconceptions(conn, runs)
            pending = [_item_payload(row, runs, now, conn=conn) for row in pending_rows]
            pending += [_item_payload(row, runs, now, conn=conn) for row in virtual_rows]
            pending.sort(key=_pending_sort_key)
            mastered = [_item_payload(row, runs, now, conn=conn) for row in mastered_rows]

        pending_count = review_stats["pending"] + len(virtual_rows)
        due_count = review_stats["due"] + len(virtual_rows)
        virtual = len(virtual_rows)
        stats = {
            "pending_count": pending_count,
            "due_count": due_count,
            "scheduled_count": max(0, pending_count - due_count),
            "mastered_count": review_stats["mastered"],
            "answered_today": answered,
            "correct_today": correct,
            "pending": review_stats["pending"] + virtual,
            "due": review_stats["due"] + virtual,
            "scheduled": max(0, pending_count - due_count),
            "mastered": review_stats["mastered"],
            "starred": review_stats["starred"],
            "needs_work": review_stats["needs_work"],
        }
        return {
            "pending": pending,
            "mastered": mastered,
            "bank": pending,
            "all_items": pending + mastered,
            "stats": stats,
            "focus": focus,
            "weak_concepts": weak,
            "misconceptions": misconceptions,
        }

    def _load_item(self, conn: sqlite3.Connection, item_key: str, now_text: str) -> Any:
        return _ensure_review_row(conn, item_key, now_text)

    def _item_after(self, item_key: str, now: datetime) -> dict[str, Any]:
        runs = runs_index(self.settings) if self.settings is not None else {}
        with self.db.read() as conn:
            row = conn.execute("SELECT * FROM review_items WHERE item_key = ?", (item_key,)).fetchone()
            if row is None:
                raise NotFoundError("找不到这道错题", details={"item_key": item_key})
            return _item_payload(row, runs, now, conn=conn)

    def attempt(self, item_key: str, result: str, *, now: datetime | None = None) -> dict[str, Any]:
        key = _clean_key(item_key)
        if result not in _ATTEMPT_RESULTS:
            raise ValidationError("复习结果只能是 remembered 或 forgot", details={"result": result})
        now = now or datetime.now()
        now_text = now.isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            row = self._load_item(conn, key, now_text)
            if str(row["last_result"] or "") == "mastered":
                raise ConflictError("这道题已经标记为已掌握，先在已掌握里重新加入复习", details={"item_key": key})
            state = schedule_attempt(row["interval_days"], row["ease"], result, now=now)
            correct = result == "remembered"
            forgot = result == "forgot"
            conn.execute(
                "UPDATE review_items SET due_at=?, interval_days=?, ease=?, last_result=?, updated_at=? "
                "WHERE item_key=?",
                (state["due_at"], state["interval_days"], state["ease"], state["last_result"], now_text, key),
            )
            concept = str(row["concept"] or "")
            bank.record_answer(
                conn,
                item_key=key,
                result=result,
                correct=correct,
                source="review",
                detail={
                    "concept": concept,
                    "interval_days": state["interval_days"],
                    "due_at": state["due_at"],
                },
                now_text=now_text,
            )
            bank.bump_after_attempt(conn, item_key=key, correct=correct, now_text=now_text, forgot=forgot)
            append_event(
                conn,
                "review.answered",
                "review_item",
                key,
                {
                    "item_key": key,
                    "result": result,
                    "correct": correct,
                    "concept": concept,
                    "interval_days": state["interval_days"],
                    "due_at": state["due_at"],
                },
                source="review",
            )
        if is_clean_concept(concept):
            try:
                LearnerRepository(self.db).record_signal(
                    concept,
                    "correct" if result == "remembered" else "wrong",
                    source_ref=f"review:{key}",
                    detail={"item_key": key},
                )
            except Exception:
                pass
        item = self._item_after(key, now)
        return {
            "item": item,
            "result": result,
            "next_due_at": state["due_at"],
            "interval_days": state["interval_days"],
            "ease": state["ease"],
            "last_result": state["last_result"],
        }

    def set_mastered(self, item_key: str, mastered: bool = True, *, now: datetime | None = None) -> dict[str, Any]:
        key = _clean_key(item_key)
        if not isinstance(mastered, bool):
            raise ValidationError("mastered 必须是布尔值")
        now = now or datetime.now()
        now_text = now.isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            self._load_item(conn, key, now_text)
            if mastered:
                conn.execute(
                    "UPDATE review_items SET last_result='mastered', due_at=NULL, updated_at=? WHERE item_key=?",
                    (now_text, key),
                )
                event_type = "review.item_mastered"
                answer_result = "mastered"
            else:
                conn.execute(
                    "UPDATE review_items SET last_result='wrong', due_at=?, interval_days=1.0, updated_at=? "
                    "WHERE item_key=?",
                    (now_text, now_text, key),
                )
                event_type = "review.item_reopened"
                answer_result = "reopened"
            bank.record_answer(
                conn,
                item_key=key,
                result=answer_result,
                correct=mastered,
                source="review",
                detail={"mastered": mastered},
                now_text=now_text,
            )
            append_event(conn, event_type, "review_item", key, {"item_key": key, "mastered": mastered}, source="review")
        return self._item_after(key, now)

    def flag(self, item_key: str, *, starred: bool | None = None, needs_work: bool | None = None) -> dict[str, Any]:
        """Update starred / needs_work flags; unknown item raises 404."""
        key = _clean_key(item_key)
        now = datetime.now()
        now_text = now.isoformat(timespec="seconds")
        with self.db.transaction() as conn:
            self._load_item(conn, key, now_text)
            affected = bank.apply_flag(conn, key, starred=starred, needs_work=needs_work)
            if affected == 0:
                raise NotFoundError("找不到这道错题", details={"item_key": key})
        return self._item_after(key, now)