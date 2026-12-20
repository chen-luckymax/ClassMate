"""Import legacy learner/review/focus JSON files into the SQLite core."""

from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .core import append_event, now_iso
from .legacy_import_common import (
    _exists,
    _file_hash,
    _hash,
    _note_key,
    _optional_text,
    _save_source,
    _stored_source,
)

_LEARNER_SOURCE = "learner.json"
_LEARNER_OWNER = _LEARNER_SOURCE
_REVIEW_SOURCE = "pet_review.json"
_FOCUS_SOURCE = "pet_focus_log.json"


def _import_learner(
    conn, root: Path, warnings: list[str], counts: dict[str, int],
    *, safe_json, importer_version: int, force: bool = False, failures: list[str] | None = None,
) -> None:
    path = root / "learner.json"
    if not path.is_file():
        return
    file_hash = _file_hash(path)
    stored_hash, prev = _stored_source(conn, _LEARNER_SOURCE)
    if (
        not force
        and stored_hash == file_hash
        and prev.get("importer_version") == importer_version
    ):
        return
    profile = safe_json(path, warnings, "learner.json", failures)
    if profile is None:
        return
    now = now_iso()

    concepts: list[str] = []
    raw_concepts = profile.get("learned_concepts")
    if raw_concepts is None:
        raw_concepts = []
    if not isinstance(raw_concepts, list):
        warnings.append("learner.json learned_concepts 不是数组，已跳过")
        raw_concepts = []
    for i, raw_name in enumerate(raw_concepts):
        if not isinstance(raw_name, str):
            warnings.append(f"learner.json learned_concepts[{i}] 不是字符串，已跳过")
            continue
        concept = raw_name.strip()
        if concept:
            concepts.append(concept)
    # Preserve order while removing duplicate names.
    concepts = list(dict.fromkeys(concepts))

    pitfalls: list[dict[str, str]] = []
    clean_pitfalls: list[Any] = []
    raw_pitfalls = profile.get("pitfalls_hit")
    if raw_pitfalls is None:
        raw_pitfalls = []
    if not isinstance(raw_pitfalls, list):
        warnings.append("learner.json pitfalls_hit 不是数组，已跳过")
        raw_pitfalls = []
    for i, item in enumerate(raw_pitfalls):
        if isinstance(item, str):
            error = item.strip()
            if not error:
                warnings.append(f"learner.json pitfalls_hit[{i}] 为空，已跳过")
                continue
            pitfalls.append({"error": error, "cause": "", "concept": "", "last_at": now})
            clean_pitfalls.append(item)
            continue
        if not isinstance(item, dict):
            warnings.append(f"learner.json pitfalls_hit[{i}] 不是对象或字符串，已跳过")
            continue
        raw_error = item.get("error")
        if raw_error is None or raw_error == "":
            raw_error = item.get("cause")
        if not isinstance(raw_error, str) or not raw_error.strip():
            warnings.append(f"learner.json pitfalls_hit[{i}].error 字段类型异常，已跳过")
            continue
        error = raw_error.strip()
        cause_text, ok = _optional_text(item, "cause", label="learner.json pitfalls_hit", idx=i, warnings=warnings)
        if not ok:
            continue
        concept_text, ok = _optional_text(item, "concept", label="learner.json pitfalls_hit", idx=i, warnings=warnings)
        if not ok:
            continue
        date_text, ok = _optional_text(item, "date", label="learner.json pitfalls_hit", idx=i, warnings=warnings)
        if not ok:
            continue
        pitfalls.append({
            "error": error,
            "cause": cause_text,
            "concept": concept_text,
            "last_at": date_text or now,
        })
        clean_pitfalls.append(item)

    raw_name = profile.get("name")
    if raw_name is None:
        clean_name = ""
    elif isinstance(raw_name, str):
        clean_name = raw_name.strip()
    else:
        warnings.append("learner.json name 字段类型异常，已跳过")
        clean_name = ""

    clean_profile = dict(profile)
    clean_profile["name"] = clean_name
    clean_profile["learned_concepts"] = concepts
    clean_profile["pitfalls_hit"] = clean_pitfalls

    prev_concepts = {str(x) for x in prev.get("concepts", []) if isinstance(x, str)}
    prev_pitfalls: set[tuple[str, str]] = set()
    raw_prev_pitfalls = prev.get("pitfalls", [])
    if isinstance(raw_prev_pitfalls, list):
        for pair in raw_prev_pitfalls:
            if isinstance(pair, (list, tuple)) and len(pair) == 2 and all(isinstance(x, str) for x in pair):
                prev_pitfalls.add((pair[0], pair[1]))
    new_concepts = set(concepts)
    new_pitfalls = {(p["error"], p["concept"]) for p in pitfalls}

    # Remove only rows owned by this importer that are no longer in learner.json;
# rows created by another learner source are left untouched. Pre-v3 rows were
# claimed once by migration_3 from the old import summary.
    for concept in sorted(prev_concepts - new_concepts):
        conn.execute(
            "DELETE FROM concepts WHERE name = ? AND source_ref = ? "
            "AND NOT EXISTS (SELECT 1 FROM mastery_evidence WHERE mastery_evidence.concept = concepts.name)",
            (concept, _LEARNER_OWNER),
        )
    for error, concept in sorted(prev_pitfalls - new_pitfalls):
        conn.execute(
            "DELETE FROM pitfalls WHERE error = ? AND concept = ? AND source_ref = ?",
            (error, concept, _LEARNER_OWNER),
        )

    profile_existed = _exists(conn, "learner_profile", "id", 1)
    conn.execute(
        "INSERT INTO learner_profile (id, data_json, updated_at) VALUES (1, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET data_json=excluded.data_json, updated_at=excluded.updated_at",
        (json.dumps(clean_profile, ensure_ascii=False), now),
    )
    if not profile_existed:
        counts["learner_profile"] += 1

    for concept in concepts:
        existed = _exists(conn, "concepts", "name", concept)
        conn.execute(
            "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, source_ref, mastery, confidence) "
            "VALUES (?, 'learned', 0.7, 1, ?, ?, ?, 0.7, 0.2) "
            "ON CONFLICT(name) DO UPDATE SET last_at=excluded.last_at "
            "WHERE concepts.source_ref = excluded.source_ref",
            (concept, now, now, _LEARNER_OWNER),
        )
        if not existed:
            counts["concepts"] += 1

    for item in pitfalls:
        key = (item["error"], item["concept"])
        existed = conn.execute(
            "SELECT 1 FROM pitfalls WHERE error = ? AND concept = ? LIMIT 1",
            key,
        ).fetchone() is not None
        conn.execute(
            "INSERT INTO pitfalls (error, cause, concept, hit_count, first_at, last_at, source_ref) "
            "VALUES (?,?,?,1,?,?,?) "
            "ON CONFLICT(error, concept) DO UPDATE SET cause=excluded.cause, last_at=excluded.last_at "
            "WHERE pitfalls.source_ref = excluded.source_ref",
            (item["error"], item["cause"], item["concept"], item["last_at"], item["last_at"], _LEARNER_OWNER),
        )
        if not existed:
            counts["pitfalls"] += 1

    append_event(
        conn,
        "legacy.imported",
        "learner_profile",
        "1",
        {"source": "learner.json", "learned_concepts": len(concepts)},
        source="legacy_import",
    )
    _save_source(
        conn,
        _LEARNER_SOURCE,
        file_hash,
        {
            "concepts": sorted(new_concepts),
            "pitfalls": [list(pair) for pair in sorted(new_pitfalls)],
            "importer_version": importer_version,
        },
        now,
    )


def _import_review(
    conn, data_dir: Path, warnings: list[str], counts: dict[str, int],
    *, safe_json, importer_version: int, force: bool = False, failures: list[str] | None = None,
) -> None:
    path = data_dir / "pet_review.json"
    if not path.is_file():
        return
    file_hash = _file_hash(path)
    stored_hash, prev = _stored_source(conn, _REVIEW_SOURCE)
    if (
        not force
        and stored_hash == file_hash
        and prev.get("importer_version") == importer_version
    ):
        return
    state = safe_json(path, warnings, "pet_review.json", failures)
    if state is None:
        return
    now = now_iso()

    prev_mastered = {str(x) for x in prev.get("mastered_keys", []) if isinstance(x, str)}
    items_raw = state.get("items")
    if not items_raw:
        items_raw = state.get("queue")
    if items_raw is None:
        items_raw = []
    if not isinstance(items_raw, list):
        warnings.append("pet_review.json items/queue 不是数组，已跳过")
        items_raw = []

    item_keys: set[str] = set()
    for i, item in enumerate(items_raw):
        if not isinstance(item, dict):
            warnings.append(f"pet_review.json items[{i}] 不是对象，已跳过")
            continue
        raw_key = item.get("exercise_key")
        if raw_key is None or raw_key == "":
            raw_key = item.get("item_key")
        if raw_key is None or raw_key == "":
            raw_key = item.get("key")
        if not isinstance(raw_key, str) or not raw_key.strip():
            warnings.append(f"pet_review.json items[{i}] 缺少合法 key，已跳过")
            continue
        key = raw_key.strip()
        try:
            question = _note_key(item.get("question"))
            answer = _note_key(item.get("answer"))
            concept = _note_key(item.get("concept"))
            due_raw = item.get("due_at")
            if due_raw is None or due_raw == "":
                due_at: str | None = None
            elif isinstance(due_raw, str):
                due_at = due_raw.strip() or None
            else:
                raise ValueError("due_at")
            interval_raw = item.get("interval_days")
            if interval_raw is None or interval_raw == "":
                interval = 1.0
            elif isinstance(interval_raw, bool):
                raise ValueError("interval_days")
            else:
                interval = float(interval_raw)
                if not math.isfinite(interval):
                    raise ValueError("interval_days")
            ease_raw = item.get("ease")
            if ease_raw is None or ease_raw == "":
                ease = 2.5
            elif isinstance(ease_raw, bool):
                raise ValueError("ease")
            else:
                ease = float(ease_raw)
                if not math.isfinite(ease):
                    raise ValueError("ease")
            result_raw = item.get("last_result")
            if result_raw is None or result_raw == "":
                last_result = "wrong"
            elif isinstance(result_raw, str):
                last_result = result_raw.strip() or "wrong"
            else:
                raise ValueError("last_result")
            last_at_raw = item.get("last_at")
            if last_at_raw is None or last_at_raw == "":
                last_at = now
            elif isinstance(last_at_raw, str):
                last_at = last_at_raw.strip() or now
            else:
                raise ValueError("last_at")
        except (TypeError, ValueError):
            warnings.append(f"pet_review.json items[{i}] 字段类型异常，已跳过")
            continue

        existed = _exists(conn, "review_items", "item_key", key)
        conn.execute(
            "INSERT INTO review_items "
            "(id, item_key, question, answer, concept, due_at, interval_days, ease, last_result, source_ref, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET "
            "question=excluded.question, answer=excluded.answer, concept=excluded.concept, "
            "due_at=excluded.due_at, interval_days=excluded.interval_days, ease=excluded.ease, "
            "last_result=excluded.last_result, source_ref=excluded.source_ref, updated_at=excluded.updated_at",
            (
                f"rev_{_hash(key)}", key, question, answer, concept, due_at,
                interval, ease, last_result, "pet_review.json", last_at, now,
            ),
        )
        if not existed:
            counts["review_items"] += 1
        item_keys.add(key)

    mastered_raw = state.get("mastered")
    if mastered_raw is None:
        mastered_raw = {}
    if not isinstance(mastered_raw, dict):
        warnings.append("pet_review.json mastered 不是对象，已跳过")
        mastered_raw = {}
    mastered_keys: set[str] = set()
    for raw_key, when in mastered_raw.items():
        if not isinstance(raw_key, str) or not raw_key.strip():
            warnings.append("pet_review.json mastered 含空 key，已跳过")
            continue
        if when is not None and not isinstance(when, str):
            warnings.append(f"pet_review.json mastered[{raw_key}] 字段类型异常，已跳过")
            continue
        key = raw_key.strip()
        when_text = when.strip() if isinstance(when, str) and when.strip() else now
        existed = _exists(conn, "review_items", "item_key", key)
        conn.execute(
            "INSERT INTO review_items "
            "(id, item_key, question, answer, concept, due_at, interval_days, ease, last_result, source_ref, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(item_key) DO UPDATE SET "
            "last_result='mastered', updated_at=excluded.updated_at",
            (f"rev_{_hash(key)}", key, "", "", "", None, 1.0, 2.5, "mastered", "pet_review.json", when_text, now),
        )
        if not existed:
            counts["review_items"] += 1
        mastered_keys.add(key)

    # A key removed from mastered should no longer be reported as mastered.
    # If it is still an explicit item, the item upsert above already restored
    # that file's last_result; mastered-only keys return to the due queue.
    for key in sorted(prev_mastered - mastered_keys):
        if key in item_keys:
            continue
        conn.execute(
            "UPDATE review_items SET last_result='wrong', updated_at=? "
            "WHERE item_key=? AND last_result='mastered'",
            (now, key),
        )

    conn.execute(
        "INSERT INTO learner_prefs (key, value_json, updated_at) VALUES ('pet_review_state', ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
        (json.dumps(state, ensure_ascii=False), now),
    )
    _save_source(
        conn,
        _REVIEW_SOURCE,
        file_hash,
        {"mastered_keys": sorted(mastered_keys), "item_keys": sorted(item_keys), "importer_version": importer_version},
        now,
    )


_MAX_FOCUS_SECONDS = 7 * 86400
_MAX_FOCUS_MINUTES = 7 * 24 * 60


def _focus_elapsed(event: dict[str, Any]) -> int:
    raw_seconds = event.get("elapsed_seconds")
    if raw_seconds not in (None, ""):
        if isinstance(raw_seconds, bool):
            raise ValueError("elapsed_seconds")
        value = float(raw_seconds)
        if not math.isfinite(value) or value < 0 or value > _MAX_FOCUS_SECONDS:
            raise ValueError("elapsed_seconds")
        return max(0, int(round(value)))
    raw_minutes = event.get("minutes")
    if raw_minutes in (None, ""):
        return 0
    if isinstance(raw_minutes, bool):
        raise ValueError("minutes")
    value = float(raw_minutes)
    if not math.isfinite(value) or value < 0 or value * 60.0 > _MAX_FOCUS_SECONDS:
        raise ValueError("minutes")
    return max(0, int(round(value * 60.0)))


def _minutes_from_seconds(elapsed: int) -> int:
    # Round half up to the nearest integer minute; the core schema keeps INTEGER minutes.
    return min(_MAX_FOCUS_MINUTES, int((max(0, int(elapsed)) + 30) // 60))


def _import_focus(
    conn, data_dir: Path, warnings: list[str], counts: dict[str, int],
    *, safe_json, importer_version: int, force: bool = False, failures: list[str] | None = None,
) -> None:
    path = data_dir / "pet_focus_log.json"
    if not path.is_file():
        return
    file_hash = _file_hash(path)
    stored_hash, summary = _stored_source(conn, _FOCUS_SOURCE)
    if (
        not force
        and stored_hash == file_hash
        and summary.get("importer_version") == importer_version
    ):
        return
    store = safe_json(path, warnings, "pet_focus_log.json", failures)
    if store is None:
        return
    events = store.get("events")
    if events is None:
        events = []
    if not isinstance(events, list):
        warnings.append("pet_focus_log.json events 不是数组，已跳过")
        if failures is not None:
            failures.append("pet_focus_log.json events 不是数组")
        return
    now = now_iso()
    for i, event in enumerate(events):
        if not isinstance(event, dict):
            warnings.append(f"pet_focus_log.json events[{i}] 不是对象，已跳过")
            continue
        raw_finished = event.get("finished_at")
        if raw_finished is None or raw_finished == "":
            raw_finished = event.get("date")
        if raw_finished is None or raw_finished == "":
            warnings.append(f"pet_focus_log.json events[{i}] 缺少时间，已跳过")
            continue
        if not isinstance(raw_finished, str):
            warnings.append(f"pet_focus_log.json events[{i}].finished_at 字段类型异常，已跳过")
            continue
        finished = raw_finished.strip()
        if not finished:
            warnings.append(f"pet_focus_log.json events[{i}] 时间为空，已跳过")
            continue
        try:
            elapsed = _focus_elapsed(event)
        except (TypeError, ValueError):
            warnings.append(f"pet_focus_log.json events[{i}] 时长字段类型异常，已跳过")
            continue
        raw_kind = event.get("kind")
        if raw_kind in (None, ""):
            kind = "focus"
        elif isinstance(raw_kind, str):
            kind = "break" if raw_kind == "break" else "focus"
        else:
            warnings.append(f"pet_focus_log.json events[{i}].kind 字段类型异常，按 focus 处理")
            kind = "focus"
        completed_raw = event.get("completed")
        if isinstance(completed_raw, bool):
            completed = completed_raw
        else:
            completed = False
            if completed_raw is not None:
                warnings.append(f"pet_focus_log.json events[{i}].completed 字段类型异常，按未完成处理")
        if completed:
            if event.get("cancelled") is True:
                completed = False
            status = event.get("status")
            if isinstance(status, str) and status.strip().lower() in {
                "cancelled", "canceled", "incomplete", "abandoned",
            }:
                completed = False
        label = kind if completed else f"{kind}_incomplete"
        started = finished
        try:
            start_dt = datetime.fromisoformat(finished) - timedelta(seconds=elapsed)
            started = start_dt.isoformat(timespec="seconds")
        except (ValueError, OverflowError, OSError):
            pass
        sid = f"focus_{_hash(finished + '|' + kind + '|' + str(elapsed))}"
        minutes = _minutes_from_seconds(elapsed)
        cur = conn.execute(
            "INSERT OR IGNORE INTO focus_sessions "
            "(id, started_at, finished_at, minutes, label, source_ref) VALUES (?,?,?,?,?,?)",
            (sid, started, finished, minutes, label, "pet_focus_log.json"),
        )
        if cur.rowcount:
            counts["focus_sessions"] += 1
        else:
            conn.execute(
                "UPDATE focus_sessions SET started_at=?, finished_at=?, minutes=?, label=?, source_ref=? "
                "WHERE id=?",
                (started, finished, minutes, label, "pet_focus_log.json", sid),
            )
    _save_source(conn, _FOCUS_SOURCE, file_hash, {"events": len(events), "importer_version": importer_version}, now)
