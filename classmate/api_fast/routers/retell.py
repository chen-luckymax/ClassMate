"""Feynman retelling routes: start, answer one question, end, resume active."""

from __future__ import annotations

import logging
from typing import Any, Callable

from fastapi import FastAPI

from ...chat_store import ChatStore
from ...core import Database
from ...retell_store import RetellStore
from ...tutor.service import build_llm_generator
from ..http import PROTECTED_RESPONSES
from ..schemas import RetellAnswerRequest, RetellOut, RetellStartRequest

LOGGER = logging.getLogger("classmate.api_fast")


def _explanation_source(db: Database, explanation_id: str) -> tuple[str, str]:
    if not explanation_id:
        return "", ""
    try:
        with db.read() as conn:
            row = conn.execute(
                "SELECT concept, answer FROM explanations WHERE id=?", (explanation_id,)
            ).fetchone()
        if row is None:
            return "", ""
        return str(row["concept"] or ""), str(row["answer"] or "")
    except Exception:
        return "", ""


def _generator(settings: Any, use_model: bool, builder=build_llm_generator) -> Callable[[str], str] | None:
    if not use_model or settings is None:
        return None
    try:
        return builder(settings)
    except Exception:
        LOGGER.debug("retell model unavailable; using local judge", exc_info=True)
        return None


def _persist(db: Database, run_id: str, role: str, content: str, meta: dict[str, Any]) -> None:
    if not run_id or not content:
        return
    try:
        ChatStore(db).append(run_id, role, content, source="费曼复述", meta=meta)
    except Exception:
        LOGGER.debug("persist retell chat failed", exc_info=True)


def _question_meta(out: dict[str, Any]) -> dict[str, Any]:
    return {
        "retell_id": out["id"],
        "retell_role": "question",
        "stage": out["stage"],
        "step": out["step"],
        "total_steps": out["total_steps"],
        "concept": out["concept"],
    }


def _answer_text(out: dict[str, Any]) -> str:
    question = str(out.get("question") or "")
    feedback = str(out.get("feedback") or "")
    return f"{feedback}\n\n{question}" if question else feedback


def register_retell_routes(app: FastAPI, resolve_runtime, generator_builder=build_llm_generator) -> None:
    @app.get("/api/v1/retell/active", response_model=RetellOut | None, responses=PROTECTED_RESPONSES)
    def retell_active(run_id: str = ""):
        _, active_db, _ = resolve_runtime()
        store = RetellStore(active_db)
        session = store.active(run_id)
        return store.public(session) if session is not None else None

    @app.post("/api/v1/retell/start", response_model=RetellOut, responses=PROTECTED_RESPONSES)
    def retell_start(payload: RetellStartRequest):
        settings, active_db, _ = resolve_runtime()
        concept = payload.concept.strip()
        source_text = payload.source_text.strip()
        if payload.explanation_id and (not concept or not source_text):
            db_concept, db_answer = _explanation_source(active_db, payload.explanation_id)
            concept = concept or db_concept
            source_text = source_text or db_answer
        store = RetellStore(active_db)
        out = store.start(
            payload.run_id,
            concept,
            source_explanation_id=payload.explanation_id,
            source_text=source_text[:4000],
        )
        _persist(active_db, out["run_id"], "assistant", out["question"], _question_meta(out))
        return out

    @app.post("/api/v1/retell/{session_id}/answer", response_model=RetellOut, responses=PROTECTED_RESPONSES)
    def retell_answer(session_id: str, payload: RetellAnswerRequest):
        settings, active_db, _ = resolve_runtime()
        store = RetellStore(active_db)
        before = store.get(session_id)
        out = store.answer(
            session_id, payload.answer, generator=_generator(settings, payload.use_model, generator_builder)
        )
        run_id = out["run_id"]
        _persist(
            active_db,
            run_id,
            "user",
            payload.answer.strip(),
            {"retell_id": out["id"], "retell_role": "answer", "stage": before["stage"] if before else out["stage"]},
        )
        meta = {
            "retell_id": out["id"],
            "retell_role": "feedback",
            "stage": out["stage"],
            "step": out["step"],
            "total_steps": out["total_steps"],
            "verdict": out["verdict"],
            "score": out["score"],
            "status": out["status"],
            "question": out["question"],
            "concept": out["concept"],
        }
        _persist(active_db, run_id, "assistant", _answer_text(out), meta)
        return out

    @app.post("/api/v1/retell/{session_id}/end", response_model=RetellOut, responses=PROTECTED_RESPONSES)
    def retell_end(session_id: str):
        _, active_db, _ = resolve_runtime()
        store = RetellStore(active_db)
        before = store.get(session_id)
        out = store.end(session_id)
        if before is not None and before["status"] == "active":
            _persist(active_db, out["run_id"], "assistant", out["feedback"], {
                "retell_id": out["id"],
                "retell_role": "end",
                "status": out["status"],
                "concept": out["concept"],
            })
        return out