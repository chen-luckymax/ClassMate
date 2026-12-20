"""Learner and tutor routes, including guarded explanation SSE streaming."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from fastapi import FastAPI, Request

from ...core import ClassMateError, Database
from ...learner import LearnerRepository
from ...tutor import TutorService
from ...tutor.focus_flow import normalize_explanation_prefs
from ..http import (
    PROTECTED_RESPONSES,
    STREAM_ERROR_RESPONSES,
    SSEStreamingResponse,
    sse,
)
from ..schemas import (
    ExplanationOut,
    ExplanationPreferencesOut,
    ExplanationPreferencesPatch,
    ExplanationRequest,
    LearnerMeOut,
    LearnerSignalOut,
    LearnerSignalRequest,
)

LOGGER = logging.getLogger("classmate.api_fast")


def tutor_for(
    settings: Any,
    db: Database,
    use_model: bool,
    generator_builder: Callable[[Any], Callable[[str], str] | None],
) -> TutorService:
    generator = generator_builder(settings) if use_model else None
    return TutorService(db, settings=settings, generator=generator)


def _read_explanation_row(db: Database, explanation_id: str) -> dict[str, Any]:
    """Read persisted explanation metadata; graceful fallback on missing table/columns."""
    if not explanation_id:
        return {}
    try:
        with db.read() as conn:
            row = conn.execute(
                "SELECT level, source_kind, focus_text, verdict FROM explanations WHERE id=?",
                (explanation_id,),
            ).fetchone()
        if row is None:
            return {}
        return {
            "level": row["level"] or "",
            "source_kind": row["source_kind"] or "",
            "focus_text": row["focus_text"] or "",
            "verdict": row["verdict"] or "",
        }
    except Exception:
        return {}


def _enrich_explanation(db: Database, result: dict[str, Any], fallback_focus_text: str) -> dict[str, Any]:
    """Merge DB-persisted metadata (focus_text/verdict) into an explanation result."""
    row = _read_explanation_row(db, str(result.get("id") or ""))
    result.setdefault("level", row.get("level", ""))
    result.setdefault("strategy", "")
    result.setdefault("source_kind", row.get("source_kind", ""))
    result.setdefault("verdict", row.get("verdict", ""))
    result["focus_text"] = row.get("focus_text", "") or fallback_focus_text or ""
    return result


def _history_turns(payload: ExplanationRequest) -> list[dict[str, str]] | None:
    """Convert validated history turns to plain dicts for the tutor service.

    The service's ``clean_history`` still strips control characters, sanitizes
    injection payloads and applies the per-turn / total length limits.
    """
    if not payload.history:
        return None
    return [turn.model_dump() for turn in payload.history]


async def explanation_events(request: Request, tutor: TutorService, db: Database, payload: ExplanationRequest):
    # Send a comment immediately so a slow model does not leave the connection
    # silent before headers/first event; comments are ignored by SSE parsers.
    yield ": waiting\n\n"
    if await request.is_disconnected():
        return
    yield sse("status", {"stage": "thinking", "model": bool(payload.use_model)})
    if await request.is_disconnected():
        return
    try:
        result = await asyncio.to_thread(
            tutor.explain,
            payload.question,
            media_id=payload.media_id,
            playhead=payload.playhead,
            concept=payload.concept,
            top_k=payload.top_k,
            model_requested=payload.use_model,
            history=_history_turns(payload),
            focus_text=payload.focus_text,
            focus_context=payload.focus_context,
            level=payload.level,
            strategy=payload.strategy,
            source_kind=payload.source_kind,
        )
    except ClassMateError as exc:
        yield sse("error", {"code": exc.code, "message": exc.message, "details": exc.details})
        return
    except Exception:
        LOGGER.exception("explanation stream failed")
        yield sse("error", {"code": "internal_error", "message": "讲解生成失败，请稍后再试"})
        return
    result = _enrich_explanation(db, result, payload.focus_text)
    if await request.is_disconnected():
        return
    yield sse(
        "start",
        {
            "id": result["id"],
            "mode": result["mode"],
            "grounded": result["grounded"],
            "degraded": result["degraded"],
            "concept": result["concept"],
            "level": result.get("level", ""),
            "source_kind": result.get("source_kind", ""),
        },
    )
    for anchor in result["anchors"]:
        yield sse("anchor", anchor)
    answer = str(result["answer"] or "")
    for index in range(0, len(answer), 64):
        if await request.is_disconnected():
            return
        yield sse("delta", {"text": answer[index : index + 64]})
    if await request.is_disconnected():
        return
    yield sse("done", result)


def register_tutor_routes(app: FastAPI, resolve_runtime, generator_builder) -> None:
    @app.post("/api/v1/learner/signals", response_model=LearnerSignalOut, responses=PROTECTED_RESPONSES)
    def learner_signal(payload: LearnerSignalRequest):
        _, active_db, _ = resolve_runtime()
        return LearnerRepository(active_db).record_signal(
            payload.concept,
            payload.signal,
            source_ref=payload.source_ref,
            media_id=payload.media_id,
            score=payload.score,
            detail=payload.detail,
            misconception_text=payload.misconception_text,
        )

    @app.get("/api/v1/learner/me", response_model=LearnerMeOut, responses=PROTECTED_RESPONSES)
    def learner_me():
        _, active_db, _ = resolve_runtime()
        return LearnerRepository(active_db).get_me()

    @app.get(
        "/api/v1/learner/explanation-preferences",
        response_model=ExplanationPreferencesOut,
        responses=PROTECTED_RESPONSES,
    )
    def explanation_prefs_get():
        _, active_db, _ = resolve_runtime()
        raw = LearnerRepository(active_db).list_preferences()
        return {"preferences": raw, "effective": normalize_explanation_prefs(raw)}

    @app.patch(
        "/api/v1/learner/explanation-preferences",
        response_model=ExplanationPreferencesOut,
        responses=PROTECTED_RESPONSES,
    )
    def explanation_prefs_patch(payload: ExplanationPreferencesPatch):
        if payload.style is None and payload.analogy is None and payload.length is None:
            raise ClassMateError(
                "请求参数不合法",
                code="validation_error",
                status_code=422,
                details={"body": "empty patch"},
            )
        _, active_db, _ = resolve_runtime()
        values: dict[str, Any] = {}
        if payload.style is not None:
            values["explanation.style"] = payload.style
        if payload.analogy is not None:
            values["explanation.analogy"] = payload.analogy
        if payload.length is not None:
            values["explanation.length"] = payload.length
        LearnerRepository(active_db).set_preferences(values)
        raw = LearnerRepository(active_db).list_preferences()
        return {"preferences": raw, "effective": normalize_explanation_prefs(raw)}

    @app.post("/api/v1/explanations", response_model=ExplanationOut, responses=PROTECTED_RESPONSES)
    def explanations(payload: ExplanationRequest):
        active_settings, active_db, _ = resolve_runtime()
        result = tutor_for(active_settings, active_db, payload.use_model, generator_builder).explain(
            payload.question,
            media_id=payload.media_id,
            playhead=payload.playhead,
            concept=payload.concept,
            top_k=payload.top_k,
            model_requested=payload.use_model,
            history=_history_turns(payload),
            focus_text=payload.focus_text,
            focus_context=payload.focus_context,
            level=payload.level,
            strategy=payload.strategy,
            source_kind=payload.source_kind,
        )
        return _enrich_explanation(active_db, result, payload.focus_text)

    @app.post(
        "/api/v1/explanations/stream",
        response_class=SSEStreamingResponse,
        responses={
            **STREAM_ERROR_RESPONSES,
            200: {
                "description": "SSE 事件流：status? → start → anchor* → delta* → done（或 error）",
                "content": {"text/event-stream": {"schema": {"type": "string"}}},
            },
        },
    )
    async def explanations_stream(request: Request, payload: ExplanationRequest):
        active_settings, active_db, _ = resolve_runtime()
        tutor = tutor_for(active_settings, active_db, payload.use_model, generator_builder)
        return SSEStreamingResponse(
            explanation_events(request, tutor, active_db, payload),
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )