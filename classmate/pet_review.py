"""Wrong-answer review queue, daily reminder gate and mastery write-back."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .utils import atomic_write_json, read_json

REVIEW_STATE_FILE = "pet_review.json"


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


def load_review_state(settings: Any) -> dict[str, Any]:
    data = read_json(_state_path(settings), {}) or {}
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


def save_review_state(settings: Any, state: dict[str, Any]) -> None:
    try:
        atomic_write_json(_state_path(settings), state)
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
    """Write a passed redo back to learned concepts and the local review log."""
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
    state = load_review_state(settings)
    state["mastered"][key] = today or datetime.now().date().isoformat()
    save_review_state(settings, state)
    return mastered


def concept_for_exercise(exercise: Any) -> str:
    title = str(getattr(exercise, "title", "") or "").strip()
    source = str(getattr(exercise, "source", "") or "").strip()
    if title and title not in {"练习", "试一试"}:
        return title
    return source or title or "练习题"