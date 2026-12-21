"""SQLite persistence + orchestration for Feynman retelling sessions."""

from __future__ import annotations

import json
import uuid
from typing import Any, Callable

from .core import ClassMateError, Database
from .core.clock import now_iso
from .learner import LearnerRepository
from .retell import (
    MAX_ATTEMPTS_PER_STAGE,
    MAX_TURNS,
    STAGES,
    TOTAL_STEPS,
    Evaluation,
    evaluate_answer,
    model_evaluate,
    single_question,
    stage_question,
)

_ACTIVE = "active"
_COMPLETED = "completed"
_NEEDS_REVIEW = "needs_review"
_ENDED = "ended"


def _clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _load_turns(raw: Any) -> list[dict[str, Any]]:
    try:
        data = json.loads(raw or "[]")
    except Exception:
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


class RetellStore:
    """One active session per run; every answer is judged before the next ask."""

    def __init__(self, db: Database):
        self.db = db

    def _row_to_session(self, row: Any) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "run_id": str(row["run_id"] or ""),
            "concept": str(row["concept"] or ""),
            "source_explanation_id": str(row["source_explanation_id"] or ""),
            "source_text": str(row["source_text"] or ""),
            "status": str(row["status"] or _ACTIVE),
            "stage": int(row["stage"] or 0),
            "attempts": int(row["attempts"] or 0),
            "question": str(row["question"] or ""),
            "last_feedback": str(row["last_feedback"] or ""),
            "last_verdict": str(row["last_verdict"] or ""),
            "last_score": int(row["last_score"] or 0),
            "turns": _load_turns(row["turns_json"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def _fetch(self, conn: Any, session_id: str) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM retell_sessions WHERE id=?", (session_id,)).fetchone()
        return self._row_to_session(row) if row is not None else None

    def public(self, session: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": session["id"],
            "run_id": session["run_id"],
            "concept": session["concept"],
            "status": session["status"],
            "stage": session["stage"],
            "step": min(TOTAL_STEPS, session["stage"] + 1),
            "total_steps": TOTAL_STEPS,
            "attempts": session["attempts"],
            "turn_count": len(session["turns"]),
            "question": session["question"],
            "feedback": session["last_feedback"],
            "verdict": session["last_verdict"],
            "score": session["last_score"],
            "can_continue": session["status"] == _ACTIVE,
        }

    def start(
        self,
        run_id: str,
        concept: str,
        *,
        source_explanation_id: str = "",
        source_text: str = "",
    ) -> dict[str, Any]:
        run = _clean(run_id, 160)
        topic = _clean(concept, 60) or "刚才这段"
        question = stage_question(0, topic)
        now = now_iso()
        session_id = f"rt_{uuid.uuid4().hex[:12]}"
        with self.db.transaction() as conn:
            # Only one active retell per run: older active sessions are closed.
            conn.execute(
                "UPDATE retell_sessions SET status=?, updated_at=? WHERE run_id=? AND status=?",
                (_ENDED, now, run, _ACTIVE),
            )
            conn.execute(
                "INSERT INTO retell_sessions (id, run_id, concept, source_explanation_id, source_text, "
                "status, stage, attempts, question, last_feedback, last_verdict, last_score, turns_json, "
                "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    session_id, run, topic, _clean(source_explanation_id, 160), _clean(source_text, 4000),
                    _ACTIVE, 0, 0, question, "", "", 0, "[]", now, now,
                ),
            )
            session = self._fetch(conn, session_id)
        return self.public(session or {})

    def get(self, session_id: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            return self._fetch(conn, _clean(session_id, 80))

    def active(self, run_id: str) -> dict[str, Any] | None:
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM retell_sessions WHERE run_id=? AND status=? ORDER BY updated_at DESC LIMIT 1",
                (_clean(run_id, 160), _ACTIVE),
            ).fetchone()
            return self._row_to_session(row) if row is not None else None

    def _judge(
        self,
        session: dict[str, Any],
        answer: str,
        generator: Callable[[str], str] | None,
    ) -> Evaluation:
        stage_name = STAGES[max(0, min(TOTAL_STEPS - 1, session["stage"]))]
        concept, source_text = session["concept"], session["source_text"]
        fallback = evaluate_answer(stage_name, answer, concept, source_text)
        if fallback.verdict == "pass" and session["stage"] < TOTAL_STEPS - 1:
            default_q = stage_question(session["stage"] + 1, concept)
        else:
            retry = session["attempts"] + 1 >= MAX_ATTEMPTS_PER_STAGE
            default_q = stage_question(session["stage"], concept, retry=retry and fallback.verdict != "pass")
        judged = model_evaluate(
            generator,
            stage=stage_name,
            answer=answer,
            concept=concept,
            source_text=source_text,
            history=session["turns"],
            fallback_question=default_q,
        )
        return judged or Evaluation(fallback.verdict, fallback.score, fallback.feedback, default_q)

    def answer(
        self,
        session_id: str,
        answer: str,
        *,
        generator: Callable[[str], str] | None = None,
    ) -> dict[str, Any]:
        text = _clean(answer, 4000)
        if len(text) < 1:
            raise ClassMateError("先写几句你自己的话，再提交复述", code="validation_error", status_code=422)
        with self.db.read() as conn:
            session = self._fetch(conn, _clean(session_id, 80))
        if session is None:
            raise ClassMateError("这次复述找不到了，重新点「讲给我听」开始吧", code="not_found", status_code=404)
        if session["status"] != _ACTIVE:
            raise ClassMateError("这次复述已经结束了，重新开始一轮吧", code="conflict", status_code=409)
        judged = self._judge(session, text, generator)
        now = now_iso()
        stage = session["stage"]
        turns = list(session["turns"])
        turns.append(
            {
                "question": session["question"],
                "answer": text,
                "verdict": judged.verdict,
                "score": judged.score,
                "feedback": judged.feedback,
                "stage": stage,
                "created_at": now,
            }
        )
        status, next_stage, attempts, question, feedback = self._advance(session, judged, turns)
        if status == _COMPLETED:
            next_stage = TOTAL_STEPS - 1
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE retell_sessions SET status=?, stage=?, attempts=?, question=?, last_feedback=?, "
                "last_verdict=?, last_score=?, turns_json=?, updated_at=? WHERE id=?",
                (
                    status, next_stage, attempts, question, feedback, judged.verdict, judged.score,
                    json.dumps(turns[-24:], ensure_ascii=False), now, session["id"],
                ),
            )
            updated = self._fetch(conn, session["id"])
        result = self.public(updated or {})
        if status in {_COMPLETED, _NEEDS_REVIEW}:
            self._record_outcome(updated or {})
        return result

    def _advance(
        self,
        session: dict[str, Any],
        judged: Evaluation,
        turns: list[dict[str, Any]],
    ) -> tuple[str, int, int, str, str]:
        stage = session["stage"]
        concept = session["concept"]
        if judged.verdict == "pass":
            if stage >= TOTAL_STEPS - 1:
                summary = f"{judged.feedback} 你已经把「{concept}」讲清楚了，这次费曼复述完成。"
                return _COMPLETED, stage, session["attempts"], "", summary
            next_stage = stage + 1
            return _ACTIVE, next_stage, 0, stage_question(next_stage, concept), judged.feedback
        attempts = session["attempts"] + 1
        if len(turns) >= MAX_TURNS:
            summary = f"{judged.feedback} 这次先到这儿。建议回头再看一眼「{concept}」的讲解，下次再讲给我听。"
            return _NEEDS_REVIEW, stage, attempts, "", summary
        retry = attempts >= MAX_ATTEMPTS_PER_STAGE
        fallback_q = stage_question(stage, concept, retry=retry)
        asked = single_question(judged.next_question, fallback_q) if judged.next_question else fallback_q
        return _ACTIVE, stage, attempts, asked, judged.feedback

    def _record_outcome(self, session: dict[str, Any]) -> None:
        concept = str(session.get("concept") or "").strip()
        if not concept:
            return
        passed = session.get("status") == _COMPLETED
        try:
            LearnerRepository(self.db).record_signal(
                concept[:24],
                "self_check_pass" if passed else "self_check_fail",
                source_ref=f"retell:{session['id']}",
                media_id=session.get("run_id", ""),
                score=max(0.0, min(1.0, float(session.get("last_score", 0)) / 100.0)),
                detail={"retell_id": session["id"], "turns": len(session.get("turns") or [])},
                misconception_text="" if passed else f"费曼复述还没讲清「{concept[:24]}」",
            )
        except Exception:
            # Evidence recording must never block the learner-facing reply.
            pass

    def end(self, session_id: str) -> dict[str, Any]:
        with self.db.transaction() as conn:
            session = self._fetch(conn, _clean(session_id, 80))
            if session is None:
                raise ClassMateError("这次复述找不到了", code="not_found", status_code=404)
            if session["status"] == _ACTIVE:
                conn.execute(
                    "UPDATE retell_sessions SET status=?, question=?, last_feedback=?, updated_at=? WHERE id=?",
                    (_ENDED, "", "好呀，这次先讲到这。想继续时再点「讲给我听」～", now_iso(), session["id"]),
                )
                session = self._fetch(conn, session["id"])
        return self.public(session or {})