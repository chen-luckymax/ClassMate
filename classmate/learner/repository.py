"""DB-only learner repository: evidence, concepts, misconceptions, prefs, slices."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from ..core import Database, ValidationError, append_event, now_iso
from .concepts import clean_concept_name
from .rules import SIGNAL_RULES, apply_signal

_PREF_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_SOURCE_RE = re.compile(r"^[\w.:/@-]{0,160}$", re.UNICODE)
_MEDIA_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,160}$")
_ALLOWED_PREF_TYPES = (str, int, float, bool, list, dict, type(None))


def _clean_text(value: Any, name: str, *, limit: int = 160, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{name} 必须是字符串")
    text = value.strip()
    if required and not text:
        raise ValidationError(f"{name} 不能为空")
    if len(text) > limit:
        raise ValidationError(f"{name} 太长（最多 {limit} 字）")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in text):
        raise ValidationError(f"{name} 含非法控制字符")
    return text


def _clean_source(value: Any) -> str:
    text = _clean_text(value, "source_ref", limit=160)
    if text and not _SOURCE_RE.fullmatch(text):
        raise ValidationError("source_ref 格式不合法")
    return text


def _clean_detail(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValidationError("detail 必须是对象")
    try:
        encoded_detail = json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValidationError("detail 不是合法的 JSON 数据") from exc
    if len(encoded_detail) > 4000:
        raise ValidationError("detail 太大（最多 4000 字符）")
    return dict(value)


def _clean_finite(value: Any, name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValidationError(f"{name} 必须是数字")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} 必须是数字") from exc
    if not math.isfinite(number):
        raise ValidationError(f"{name} 必须是有限数字")
    return number


def _id(prefix: str, text: str) -> str:
    return f"{prefix}_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]}"


class LearnerRepository:
    """Single write path for new learner signals/preferences/evidence."""

    def __init__(self, db: Database):
        self.db = db

    # -- writes -------------------------------------------------------------
    def record_signal(
        self,
        concept: str,
        signal: str,
        *,
        source_ref: str = "api",
        media_id: str = "",
        score: float | None = None,
        detail: dict[str, Any] | None = None,
        misconception_text: str = "",
    ) -> dict[str, Any]:
        cleaned_concept = clean_concept_name(concept)
        if not cleaned_concept:
            raise ValidationError("概念名称不清晰，无法作为概念标签")
        concept = cleaned_concept
        signal = _clean_text(signal, "signal", limit=40, required=True)
        if signal not in SIGNAL_RULES:
            raise ValidationError(f"未知学习信号：{signal}")
        source_ref = _clean_source(source_ref) or "api"
        media_id = _clean_text(media_id, "media_id", limit=160)
        if media_id and (media_id in {".", ".."} or not _MEDIA_ID_RE.fullmatch(media_id)):
            raise ValidationError("media_id 格式不合法")
        score = _clean_finite(score, "score")
        if score is not None and not 0.0 <= score <= 1.0:
            raise ValidationError("score 必须在 0 到 1 之间")
        clean_detail = _clean_detail(detail)
        mis_text = _clean_text(misconception_text, "misconception_text", limit=240)
        now = now_iso()
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT mastery, confidence, seen_count FROM concepts WHERE name = ?", (concept,)
            ).fetchone()
            try:
                mastery = float(row["mastery"]) if row is not None and row["mastery"] is not None else 0.5
                confidence = float(row["confidence"]) if row is not None and row["confidence"] is not None else 0.0
                seen = int(row["seen_count"]) if row is not None and row["seen_count"] is not None else 0
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValidationError("概念记录损坏，无法读取掌握度") from exc
            try:
                outcome = apply_signal(mastery, confidence, seen, signal)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            signal_owner = f"signal:{source_ref}"[:160]
            if row is None:
                conn.execute(
                    "INSERT INTO concepts (name, status, strength, seen_count, first_at, last_at, "
                    "source_ref, mastery, confidence) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        concept, outcome.status, outcome.mastery, outcome.seen_count,
                        now, now, signal_owner, outcome.mastery, outcome.confidence,
                    ),
                )
            else:
                conn.execute(
                    "UPDATE concepts SET status=?, strength=?, seen_count=?, last_at=?, "
                    "mastery=?, confidence=?, source_ref=? WHERE name=?",
                    (
                        outcome.status, outcome.mastery, outcome.seen_count, now,
                        outcome.mastery, outcome.confidence, signal_owner, concept,
                    ),
                )
            cur = conn.execute(
                "INSERT INTO mastery_evidence (concept, signal, score, weight, source_ref, media_id, "
                "detail_json, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    concept, signal, score, outcome.weight, source_ref, media_id,
                    json.dumps(clean_detail, ensure_ascii=False, allow_nan=False), now,
                ),
            )
            misconception_id = ""
            if outcome.creates_misconception:
                raw_example = clean_detail.get("example") or clean_detail.get("question") or ""
                example = _clean_text(raw_example if isinstance(raw_example, str) else "", "example", limit=240)
                text = mis_text or f"在“{outcome.label}”信号中还没掌握「{concept}」"
                existing = conn.execute(
                    "SELECT id FROM misconceptions WHERE concept=? AND text=? AND status='open' LIMIT 1",
                    (concept, text),
                ).fetchone()
                if existing is not None:
                    misconception_id = str(existing["id"])
                    conn.execute(
                        "UPDATE misconceptions SET trigger_example=CASE WHEN ? <> '' THEN ? ELSE trigger_example END, "
                        "media_id=CASE WHEN ? <> '' THEN ? ELSE media_id END, updated_at=? WHERE id=?",
                        (example, example, media_id, media_id, now, misconception_id),
                    )
                else:
                    misconception_id = _id("mis", f"{concept}|{text}|{now}|{cur.lastrowid}")
                    conn.execute(
                        "INSERT INTO misconceptions (id, concept, text, trigger_example, status, "
                        "source_ref, media_id, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (
                            misconception_id, concept, text, example, "open",
                            source_ref, media_id, now, now,
                        ),
                    )
            payload = {
                "concept": concept,
                "signal": signal,
                "mastery": outcome.mastery,
                "confidence": outcome.confidence,
                "status": outcome.status,
                "misconception_id": misconception_id,
            }
            append_event(conn, "learner.signal_recorded", "concept", concept, payload, source="learner")
        return {
            "concept": concept,
            "signal": signal,
            "mastery": outcome.mastery,
            "confidence": outcome.confidence,
            "status": outcome.status,
            "seen_count": outcome.seen_count,
            "evidence_id": int(cur.lastrowid),
            "misconception_id": misconception_id,
        }

    def record_practice_result(
        self,
        exercise_key: str,
        correct: bool,
        *,
        concept: str,
        source_ref: str = "",
        question: str = "",
        error: str = "",
    ) -> dict[str, Any]:
        key = _clean_text(exercise_key, "exercise_key", limit=120, required=True)
        ref = _clean_source(source_ref) or f"practice:{key}"
        detail = {"exercise_key": key}
        question_text = _clean_text(question, "question", limit=300)
        error_text = _clean_text(error, "error", limit=300)
        if question_text:
            detail["question"] = question_text
        if error_text:
            detail["error"] = error_text
        return self.record_signal(
            concept,
            "correct" if correct else "wrong",
            source_ref=ref,
            score=1.0 if correct else 0.0,
            detail=detail,
            misconception_text=error_text if (not correct and error_text) else "",
        )

    def _validate_pref(self, key: str, value: Any) -> tuple[str, str]:
        key = _clean_text(key, "key", limit=80, required=True)
        if not _PREF_KEY_RE.fullmatch(key):
            raise ValidationError("偏好 key 只能包含字母、数字、点、下划线、短横线")
        if not isinstance(value, _ALLOWED_PREF_TYPES):
            raise ValidationError("偏好值类型不支持")
        try:
            encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError) as exc:
            raise ValidationError("偏好值不是合法的 JSON 数据") from exc
        if len(encoded) > 1000:
            raise ValidationError("偏好值太大（最多 1000 字符）")
        return key, encoded

    def set_preference(self, key: str, value: Any) -> dict[str, Any]:
        key, encoded = self._validate_pref(key, value)
        now = now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO explanation_prefs (key, value_json, updated_at) VALUES (?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, encoded, now),
            )
            append_event(conn, "learner.preference_set", "explanation_pref", key, {"key": key}, source="learner")
        return {"key": key, "value": value, "updated_at": now}

    def set_preferences(self, values: dict[str, Any]) -> dict[str, Any]:
        """Upsert multiple preferences in one transaction; any invalid value rolls back all."""
        if not isinstance(values, dict):
            raise ValidationError("偏好必须是对象")
        if not values:
            return {}
        validated: list[tuple[str, Any, str]] = []
        for key, value in values.items():
            clean_key, encoded = self._validate_pref(key, value)
            validated.append((clean_key, value, encoded))
        now = now_iso()
        with self.db.transaction() as conn:
            for key, _value, encoded in validated:
                conn.execute(
                    "INSERT INTO explanation_prefs (key, value_json, updated_at) VALUES (?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (key, encoded, now),
                )
            append_event(
                conn,
                "learner.preference_set",
                "explanation_pref",
                "batch",
                {"keys": sorted(values.keys())},
                source="learner",
            )
        return {key: value for key, value, _encoded in validated}

    def add_edge(
        self,
        from_concept: str,
        to_concept: str,
        *,
        relation: str = "prerequisite",
        weight: float = 0.5,
        source_ref: str = "api",
    ) -> dict[str, Any]:
        src = _clean_text(from_concept, "from_concept", limit=80, required=True)
        dst = _clean_text(to_concept, "to_concept", limit=80, required=True)
        relation = _clean_text(relation, "relation", limit=40, required=True) or "prerequisite"
        weight_num = _clean_finite(weight, "weight")
        if weight_num is None or not 0.0 <= weight_num <= 1.0:
            raise ValidationError("weight 必须在 0 到 1 之间")
        ref = _clean_source(source_ref) or "api"
        now = now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO concept_edges (from_concept, to_concept, relation, weight, source_ref, created_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(from_concept, to_concept, relation) DO UPDATE SET "
                "weight=excluded.weight, source_ref=excluded.source_ref",
                (src, dst, relation, weight_num, ref, now),
            )
        return {"from_concept": src, "to_concept": dst, "relation": relation, "weight": weight_num}

    def resolve_misconception(self, misconception_id: str) -> dict[str, Any]:
        mid = _clean_text(misconception_id, "misconception_id", limit=80, required=True)
        now = now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE misconceptions SET status='resolved', resolved_at=?, updated_at=? "
                "WHERE id=? AND status='open'",
                (now, now, mid),
            )
            if cur.rowcount == 0:
                raise ValidationError("误解不存在或已解决")
            append_event(conn, "learner.misconception_resolved", "misconception", mid, {}, source="learner")
        return {"id": mid, "status": "resolved", "resolved_at": now}

    # -- reads --------------------------------------------------------------
    def list_preferences(self) -> dict[str, Any]:
        with self.db.read() as conn:
            rows = conn.execute("SELECT key, value_json FROM explanation_prefs ORDER BY key").fetchall()
        out: dict[str, Any] = {}
        for row in rows:
            try:
                out[str(row["key"])] = json.loads(row["value_json"])
            except (TypeError, ValueError):
                continue
        return out

    def get_slice(self, concept: str = "", *, recent: int = 5) -> dict[str, Any]:
        raw_concept = _clean_text(concept, "concept", limit=80)
        concept = clean_concept_name(raw_concept)
        with self.db.read() as conn:
            concept_row = None
            if concept:
                row = conn.execute(
                    "SELECT name, status, strength, seen_count, first_at, last_at, mastery, confidence "
                    "FROM concepts WHERE name = ?",
                    (concept,),
                ).fetchone()
                if row is not None:
                    concept_row = dict(row)
                    concept_row["name"] = clean_concept_name(concept_row["name"]) or concept_row["name"]
            prerequisites = []
            if concept:
                prerequisites = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT e.from_concept, e.relation, e.weight, c.status, c.mastery "
                        "FROM concept_edges e LEFT JOIN concepts c ON c.name = e.from_concept "
                        "WHERE e.to_concept = ? ORDER BY e.weight DESC, e.from_concept LIMIT 8",
                        (concept,),
                    ).fetchall()
                ]
            misconceptions = []
            if concept:
                misconceptions = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT id, concept, text, trigger_example, status, media_id, updated_at "
                        "FROM misconceptions WHERE concept = ? AND status = 'open' "
                        "ORDER BY updated_at DESC, rowid DESC LIMIT 5",
                        (concept,),
                    ).fetchall()
                ]
            evidence = []
            if concept:
                evidence = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT signal, score, weight, source_ref, media_id, detail_json, created_at "
                        "FROM mastery_evidence WHERE concept = ? ORDER BY id DESC LIMIT ?",
                        (concept, max(1, min(int(recent), 20))),
                    ).fetchall()
                ]
            memories = [
                dict(row)
                for row in conn.execute(
                    "SELECT id, kind, text, source_ref, updated_at FROM memory_items "
                    "WHERE enabled = 1 AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 5"
                ).fetchall()
            ]
        for item in evidence:
            try:
                item["detail"] = json.loads(item.pop("detail_json") or "{}")
            except (TypeError, ValueError):
                item["detail"] = {}
        return {
            "concept": concept_row,
            "prerequisites": prerequisites,
            "misconceptions": misconceptions,
            "preferences": self.list_preferences(),
            "recent_evidence": evidence,
            "memories": memories,
        }

    def get_me(self) -> dict[str, Any]:
        with self.db.read() as conn:
            profile_row = conn.execute("SELECT data_json, updated_at FROM learner_profile WHERE id = 1").fetchone()
            raw_concepts = [
                dict(row)
                for row in conn.execute(
                    "SELECT name, status, strength, seen_count, mastery, confidence, last_at "
                    "FROM concepts ORDER BY last_at DESC LIMIT 100"
                ).fetchall()
            ]
            misconceptions = [
                dict(row)
                for row in conn.execute(
                    "SELECT id, concept, text, trigger_example, status, media_id, updated_at "
                    "FROM misconceptions WHERE status = 'open' ORDER BY updated_at DESC LIMIT 50"
                ).fetchall()
            ]
        profile: dict[str, Any] = {}
        if profile_row is not None:
            try:
                parsed = json.loads(profile_row["data_json"] or "{}")
                profile = parsed if isinstance(parsed, dict) else {}
            except (TypeError, ValueError):
                profile = {}
        concepts: list[dict[str, Any]] = []
        for item in raw_concepts:
            cleaned = clean_concept_name(item["name"])
            if not cleaned:
                continue
            item["name"] = cleaned
            concepts.append(item)
        return {
            "profile": profile,
            "concepts": concepts,
            "misconceptions": misconceptions,
            "preferences": self.list_preferences(),
        }