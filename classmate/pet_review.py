"""Wrong-answer review queue, daily reminder gate and mastery write-back."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .core import Database, append_event, now_iso
from .core.migrations import LATEST_VERSION
from .utils import read_json

REVIEW_STATE_FILE = "pet_review.json"
_REVIEW_PREF_KEY = "pet_review_state"


@dataclass(frozen=True)
class ReviewItem:
    exercise_key: str
    run_id: str = ""
    question: str = ""
    fail_count: int = 1
    last_feedback: str = ""
    last_code: str = ""
    last_at: str = ""
    last_id: int = 0

    @property
    def short_question(self) -> str:
        text = " ".join((self.question or "").split())
        return (text[:34] + "…") if len(text) > 34 else text


def _is_wrong(row: dict[str, Any]) -> bool:
    if bool(row.get("passed")):
        return False
    verdict = str(row.get("verdict") or "").lower()
    if verdict in {"uncertain", "blocked", "correct"}:
        return False
    return verdict in {"incorrect", ""} or row.get("correct") is False


def _is_passed(row: dict[str, Any]) -> bool:
    verdict = str(row.get("verdict") or "").lower()
    return bool(row.get("passed")) or verdict == "correct"


def build_review_queue(submissions: Iterable[dict[str, Any]], *, run_id: str = "") -> list[ReviewItem]:
    """Active wrong exercises whose latest submission was not yet fixed."""
    rows = []
    for row in submissions:
        if not isinstance(row, dict):
            continue
        key = str(row.get("exercise_key") or "").strip()
        if not key:
            continue
        if run_id and str(row.get("run_id") or "") != run_id:
            continue
        rows.append(row)
    rows.sort(key=lambda r: int(r.get("id") or 0))
    by_key: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_key.setdefault(str(row["exercise_key"]), []).append(row)
    items: list[ReviewItem] = []
    for key, group in by_key.items():
        latest = group[-1]
        if _is_passed(latest) or not _is_wrong(latest):
            continue
        # Count wrong attempts since the last pass; a pass resets the streak.
        last_pass_index = -1
        for i, row in enumerate(group):
            if _is_passed(row):
                last_pass_index = i
        wrong_tail = [row for row in group[last_pass_index + 1 :] if _is_wrong(row)]
        if not wrong_tail:
            continue
        last = wrong_tail[-1]
        items.append(
            ReviewItem(
                exercise_key=key,
                run_id=str(last.get("run_id") or ""),
                question=str(last.get("question") or ""),
                fail_count=len(wrong_tail),
                last_feedback=str(last.get("feedback") or ""),
                last_code=str(last.get("code") or ""),
                last_at=str(last.get("created_at") or ""),
                last_id=int(last.get("id") or 0),
            )
        )
    items.sort(key=lambda item: (-item.fail_count, -item.last_id))
    return items


def load_review_queue(settings: Any, *, run_id: str = "", limit: int = 200) -> list[ReviewItem]:
    try:
        from .archive import Archive

        with Archive(settings) as archive:
            rows = archive.recent_submissions(limit=limit)
        return build_review_queue(rows, run_id=run_id)
    except Exception:
        return []


def prioritize_exercises(exercises: Iterable[Any], queue: Iterable[ReviewItem]) -> tuple[list[Any], set[str]]:
    """Put wrong items first while preserving the note's order otherwise."""
    items = list(exercises)
    wrong_keys = {item.exercise_key for item in queue}
    wrong = [ex for ex in items if getattr(ex, "key", "") in wrong_keys]
    rest = [ex for ex in items if getattr(ex, "key", "") not in wrong_keys]
    return wrong + rest, {getattr(ex, "key", "") for ex in wrong}


def _state_path(settings: Any) -> Path:
    return Path(settings.data_dir) / REVIEW_STATE_FILE


def _rev_id(key: str) -> str:
    return f"rev_{hashlib.sha1(key.encode('utf-8')).hexdigest()[:12]}"


def _review_db(settings: Any, *, create: bool) -> Database | None:
    db = Database.from_settings(settings)
    try:
        if not db.path.is_file():
            if not create:
                return None
            db.initialize()
        elif db.version() < LATEST_VERSION:
            db.initialize()
        return db
    except Exception:
        return None


def _normalize_state(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        data = {}
    reminded = data.get("reminded")
    if not isinstance(reminded, dict):
        reminded = {}
    mastered = data.get("mastered")
    if not isinstance(mastered, dict):
        mastered = {}
    return {
        "version": 1,
        "last_ping": str(data.get("last_ping") or ""),
        "reminded": {str(k): [str(x) for x in v] for k, v in reminded.items() if isinstance(v, list)},
        "mastered": {str(k): str(v) for k, v in mastered.items()},
    }


def _state_without_mastered(state: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": 1,
        "last_ping": str(state.get("last_ping") or ""),
        "reminded": {
            str(k): [str(x) for x in v]
            for k, v in (state.get("reminded") or {}).items()
            if isinstance(v, list)
        },
    }


def _mastered_ts(when: Any) -> str:
    text = str(when or "").strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        return f"{text}T00:00:00"
    return text or now_iso()


def _mastered_date(value: Any) -> str:
    text = str(value or "").strip()
    return text[:10] if len(text) >= 10 else text


def _upsert_mastered(conn: Any, key: str, when: str, *, source: str = "pet_review") -> None:
    when_ts = _mastered_ts(when)
    row = conn.execute("SELECT 1 FROM review_items WHERE item_key = ?", (key,)).fetchone()
    if row is not None:
        conn.execute(
            "UPDATE review_items SET last_result='mastered', due_at=NULL, updated_at=? WHERE item_key=?",
            (when_ts, key),
        )
        return
    question = ""
    sub = conn.execute(
        "SELECT question FROM submissions WHERE exercise_key = ? ORDER BY id DESC LIMIT 1",
        (key,),
    ).fetchone()
    if sub is not None:
        question = str(sub["question"] or "")
    conn.execute(
        "INSERT OR IGNORE INTO review_items "
        "(id, item_key, question, answer, concept, due_at, interval_days, ease, last_result, "
        "source_ref, created_at, updated_at) VALUES (?,?,?,?,?,NULL,1.0,2.5,'mastered',?,?,?)",
        (_rev_id(key), key, question, "", "", source, when_ts, when_ts),
    )


def _import_legacy_state(conn: Any, settings: Any) -> dict[str, Any] | None:
    path = _state_path(settings)
    if not path.is_file():
        return None
    try:
        state = _normalize_state(read_json(path, {}))
    except Exception:
        return None
    for key, when in state["mastered"].items():
        if key:
            _upsert_mastered(conn, key, when, source="pet_review.json")
    stored = json.dumps(_state_without_mastered(state), ensure_ascii=False)
    conn.execute(
        "INSERT INTO learner_prefs (key, value_json, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (_REVIEW_PREF_KEY, stored, now_iso()),
    )
    return state


def load_review_state(settings: Any) -> dict[str, Any]:
    db = _review_db(settings, create=_state_path(settings).is_file())
    if db is None:
        return _normalize_state(read_json(_state_path(settings), {}) if _state_path(settings).is_file() else {})
    try:
        with db.transaction() as conn:
            pref = conn.execute(
                "SELECT value_json FROM learner_prefs WHERE key = ?", (_REVIEW_PREF_KEY,)
            ).fetchone()
            if pref is None:
                imported = _import_legacy_state(conn, settings)
                if imported is not None:
                    return imported
                base: dict[str, Any] = {}
            else:
                try:
                    parsed = json.loads(pref["value_json"] or "{}")
                except (TypeError, ValueError):
                    parsed = {}
                base = _normalize_state(parsed)
                # Existing rows from the legacy importer still carry a mastered
                # map. Fold it into review_items once, then keep only reminder
                # bookkeeping in learner_prefs.
                legacy_mastered = base.get("mastered") or {}
                if legacy_mastered:
                    for key, when in legacy_mastered.items():
                        if key:
                            _upsert_mastered(conn, key, when, source="pet_review.json")
                    conn.execute(
                        "UPDATE learner_prefs SET value_json=?, updated_at=? WHERE key=?",
                        (
                            json.dumps(_state_without_mastered(base), ensure_ascii=False),
                            now_iso(),
                            _REVIEW_PREF_KEY,
                        ),
                    )
            mastered_rows = conn.execute(
                "SELECT item_key, updated_at FROM review_items WHERE last_result = 'mastered'"
            ).fetchall()
        mastered = {
            str(row["item_key"]): _mastered_date(row["updated_at"])
            for row in mastered_rows
            if str(row["item_key"] or "").strip()
        }
        return {
            "version": 1,
            "last_ping": str(base.get("last_ping") or ""),
            "reminded": base.get("reminded", {}),
            "mastered": mastered,
        }
    except Exception:
        if _state_path(settings).is_file():
            return _normalize_state(read_json(_state_path(settings), {}))
        return _normalize_state({})


def save_review_state(settings: Any, state: dict[str, Any]) -> None:
    normalized = _normalize_state(state)
    db = _review_db(settings, create=True)
    if db is None:
        return
    try:
        with db.transaction() as conn:
            if "mastered" in state:
                wanted = {str(k): str(v) for k, v in (state.get("mastered") or {}).items() if str(k).strip()} if isinstance(state.get("mastered"), dict) else {}
                current_rows = conn.execute(
                    "SELECT item_key, updated_at FROM review_items WHERE last_result='mastered'"
                ).fetchall()
                current = {str(row["item_key"]): str(row["updated_at"] or "") for row in current_rows}
                for key, when in wanted.items():
                    if key not in current or _mastered_date(current[key]) != _mastered_date(when):
                        _upsert_mastered(conn, key, when, source="pet_review")
                for key in sorted(set(current) - set(wanted)):
                    conn.execute(
                        "UPDATE review_items SET last_result='wrong', due_at=COALESCE(due_at, ?), updated_at=? "
                        "WHERE item_key=? AND last_result='mastered'",
                        (now_iso(), now_iso(), key),
                    )
            conn.execute(
                "INSERT INTO learner_prefs (key, value_json, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (_REVIEW_PREF_KEY, json.dumps(_state_without_mastered(normalized), ensure_ascii=False), now_iso()),
            )
    except Exception:
        pass


def pick_daily_reminder(
    queue: Iterable[ReviewItem],
    state: dict[str, Any],
    today: str,
) -> tuple[ReviewItem | None, dict[str, Any]]:
    """Return at most one wrong-question nudge per day; same question never repeats."""
    state = {
        "version": 1,
        "last_ping": str(state.get("last_ping") or ""),
        "reminded": {str(k): list(v) for k, v in (state.get("reminded") or {}).items() if isinstance(v, list)},
        "mastered": dict(state.get("mastered") or {}),
    }
    if state["last_ping"] == today:
        return None, state
    already = set(state["reminded"].get(today, []))
    for item in queue:
        if item.exercise_key in already:
            continue
        next_state = dict(state)
        next_state["last_ping"] = today
        next_state["reminded"] = {today: [*sorted(already), item.exercise_key]}
        return item, next_state
    return None, state


def mark_reminder(settings: Any, state: dict[str, Any]) -> None:
    save_review_state(settings, state)


def record_review_pass(settings: Any, exercise_key: str, concept: str = "", *, today: str | None = None) -> bool:
    """Write a passed redo back to learned concepts and the unified review DB."""
    key = (exercise_key or "").strip()
    if not key:
        return False
    mastered = False
    label = " ".join((concept or "").split())[:40]
    if label:
        try:
            from .profile import ProfileStore

            store = ProfileStore(settings)
            try:
                store.add_learned_concept(label)
                mastered = True
            finally:
                store.close()
        except Exception:
            mastered = False
    db = _review_db(settings, create=True)
    if db is not None:
        when = (today or datetime.now().date().isoformat()).strip()[:32]
        try:
            with db.transaction() as conn:
                _upsert_mastered(conn, key, when, source="pet_review")
                append_event(
                    conn,
                    "review.item_mastered",
                    "review_item",
                    key,
                    {"item_key": key, "mastered": True, "source": "pet_review"},
                    source="pet_review",
                )
        except Exception:
            pass
    return mastered


def concept_for_exercise(exercise: Any) -> str:
    title = str(getattr(exercise, "title", "") or "").strip()
    source = str(getattr(exercise, "source", "") or "").strip()
    if title and title not in {"练习", "试一试"}:
        return title
    return source or title or "练习题"