"""Learner and tutor routes, including guarded explanation SSE streaming."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from fastapi import FastAPI, Request

from ... import chat_reply
from ...chat_store import ChatStore
from ...core import ClassMateError, Database
from ...learner import LearnerRepository
from ...tutor import TutorService, answer_image_data_url
from ...tutor import intent as tutor_intent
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
    on_delta: Callable[[str], None] | None = None,
) -> TutorService:
    generator = None
    if use_model:
        if on_delta is not None:
            try:
                generator = generator_builder(settings, on_delta=on_delta)
            except TypeError:
                generator = generator_builder(settings)
        else:
            generator = generator_builder(settings)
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


async def _relay_deltas(request: Request, task: "asyncio.Task[Any]", queue: "asyncio.Queue[str]", pieces: list[str]):
    """Yield delta SSE events as the worker thread pushes text pieces."""
    while True:
        if await request.is_disconnected():
            task.cancel()
            raise asyncio.CancelledError()
        if task.done():
            # Let call_soon_threadsafe callbacks already queued on the loop run.
            await asyncio.sleep(0)
            if queue.empty():
                return
        try:
            piece = await asyncio.wait_for(queue.get(), timeout=0.05)
        except asyncio.TimeoutError:
            continue
        if piece:
            pieces.append(piece)
            yield sse("delta", {"text": piece})


def _is_web_chat(payload: ExplanationRequest) -> bool:
    """Only bare casual turns (no focus/screenshot/study context) take chat."""
    if payload.image or payload.focus_text or payload.focus_context:
        return False
    if payload.source_kind or payload.concept or payload.level or payload.strategy:
        return False
    try:
        return tutor_intent.classify_intent(
            payload.question, has_run=bool(payload.media_id), settings=None, allow_llm=False
        ) == "chat"
    except Exception:
        return False


def _chat_result(payload: ExplanationRequest, reply: chat_reply.ChatReply) -> dict[str, Any]:
    return {
        "id": f"chat_{payload.media_id or 'local'}",
        "answer": reply.reply,
        "anchors": [],
        "citations": [],
        "concept": "",
        "grounded": False,
        "mode": "chat",
        "degraded": False,
        "level": payload.level,
        "strategy": payload.strategy,
        "source_kind": "chat",
    }


def _persist_chat(
    db: Database | None,
    run_id: str,
    role: str,
    content: str,
    *,
    source: str = "",
    meta: dict[str, Any] | None = None,
) -> None:
    if db is None:
        return
    try:
        ChatStore(db).append(run_id, role, content, source=source, meta=meta)
    except Exception:
        LOGGER.debug("persist chat message failed", exc_info=True)


def _user_chat_meta(payload: ExplanationRequest) -> dict[str, Any]:
    return {
        "concept": payload.concept,
        "level": payload.level,
        "strategy": payload.strategy,
        "source_kind": payload.source_kind,
        "focus_text": payload.focus_text,
        "focus_context": payload.focus_context,
        "playhead": payload.playhead,
        "has_image": bool(payload.image),
    }


def _assistant_chat_meta(
    result: dict[str, Any],
    payload: ExplanationRequest,
    *,
    error: bool = False,
    stopped: bool = False,
) -> dict[str, Any]:
    return {
        "anchors": result.get("anchors", [])[:12],
        "grounded": bool(result.get("grounded")),
        "mode": str(result.get("mode") or "scaffold"),
        "degraded": bool(result.get("degraded")),
        "explanation_id": str(result.get("id") or ""),
        "concept": str(result.get("concept") or payload.concept),
        "level": str(result.get("level") or payload.level),
        "strategy": str(result.get("strategy") or payload.strategy),
        "source_kind": str(result.get("source_kind") or payload.source_kind),
        "playhead": payload.playhead,
        "focus_text": payload.focus_text,
        "focus_context": payload.focus_context,
        "error": bool(error),
        "stopped": bool(stopped),
    }


def _result_chat_source(payload: ExplanationRequest, result: dict[str, Any]) -> str:
    if payload.image and result.get("mode") == "vision":
        return "依据截图"
    if result.get("grounded"):
        return "依据课程"
    if result.get("mode") in {"chat", "model", "vision"}:
        return "通用"
    return ""


async def explanation_events(
    request: Request,
    tutor: TutorService,
    db: Database,
    payload: ExplanationRequest,
    *,
    settings: Any = None,
    generator_builder: Callable[..., Any] | None = None,
):
    # Send a comment immediately so a slow model does not leave the connection
    # silent before headers/first event; comments are ignored by SSE parsers.
    yield ": waiting\n\n"
    if await request.is_disconnected():
        return
    run_id = str(payload.media_id or "")
    _persist_chat(db, run_id, "user", payload.question, meta=_user_chat_meta(payload))
    finished = False

    def save_answer(
        content: str,
        *,
        source: str = "",
        result: dict[str, Any] | None = None,
        error: bool = False,
        stopped: bool = False,
    ) -> None:
        nonlocal finished
        if finished:
            return
        finished = True
        if db is None:
            return
        _persist_chat(
            db,
            run_id,
            "assistant",
            content,
            source=source,
            meta=_assistant_chat_meta(result or {}, payload, error=error, stopped=stopped),
        )

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[str] = asyncio.Queue()

    def on_delta(piece: str) -> None:
        if piece:
            loop.call_soon_threadsafe(queue.put_nowait, piece)

    is_image = bool(payload.image)
    is_chat = (not is_image) and _is_web_chat(payload)
    yield sse("status", {"stage": "thinking", "model": bool(payload.use_model or is_image or is_chat)})
    if await request.is_disconnected():
        return
    if is_image:
        if settings is None:
            message = "缺少运行配置，无法看图"
            save_answer(message, error=True)
            yield sse("error", {"code": "internal_error", "message": message})
            return
        coro = asyncio.to_thread(
            answer_image_data_url,
            settings,
            payload.image,
            payload.question,
            history=_history_turns(payload),
            on_delta=on_delta,
        )
    elif is_chat:
        if settings is None:
            message = "缺少运行配置，无法回复"
            save_answer(message, error=True)
            yield sse("error", {"code": "internal_error", "message": message})
            return
        coro = asyncio.to_thread(
            chat_reply.chat_reply,
            settings,
            payload.question,
            course_title="",
            on_delta=on_delta,
        )
    else:
        active_tutor = tutor
        if generator_builder is not None and settings is not None and payload.use_model:
            active_tutor = tutor_for(settings, db, True, generator_builder, on_delta=on_delta)
        coro = asyncio.to_thread(
            active_tutor.explain,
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
    task = asyncio.create_task(coro)
    pieces: list[str] = []
    try:
        async for event in _relay_deltas(request, task, queue, pieces):
            yield event
        raw = await task
    except asyncio.CancelledError:
        if pieces:
            save_answer("".join(pieces), stopped=True)
        return
    except ClassMateError as exc:
        save_answer(exc.message, error=True)
        yield sse("error", {"code": exc.code, "message": exc.message, "details": exc.details})
        return
    except Exception as exc:
        if is_image or is_chat:
            message = str(exc) if str(exc).strip() else "小页暂时没能回复，请稍后再试"
            save_answer(message, error=True)
            yield sse("error", {"code": "vision_error" if is_image else "chat_error", "message": message})
            return
        LOGGER.exception("explanation stream failed")
        message = "讲解生成失败，请稍后再试"
        save_answer(message, error=True)
        yield sse("error", {"code": "internal_error", "message": message})
        return
    if is_image:
        result = raw
    elif is_chat:
        result = _chat_result(payload, raw)
    else:
        result = _enrich_explanation(db, raw, payload.focus_text)
    answer = str(result["answer"] or "")
    save_answer(answer, source=_result_chat_source(payload, result), result=result)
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
    if not pieces:
        # Non-streaming generator/test path keeps the old chunked replay.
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
        run_id = str(payload.media_id or "")
        _persist_chat(active_db, run_id, "user", payload.question, meta=_user_chat_meta(payload))
        try:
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
            result = _enrich_explanation(active_db, result, payload.focus_text)
        except Exception as exc:
            message = exc.message if isinstance(exc, ClassMateError) else "讲解生成失败，请稍后再试"
            _persist_chat(
                active_db,
                run_id,
                "assistant",
                message,
                meta=_assistant_chat_meta({}, payload, error=True),
            )
            raise
        _persist_chat(
            active_db,
            run_id,
            "assistant",
            str(result.get("answer") or ""),
            source=_result_chat_source(payload, result),
            meta=_assistant_chat_meta(result, payload),
        )
        return result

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
            explanation_events(
                request,
                tutor,
                active_db,
                payload,
                settings=active_settings,
                generator_builder=generator_builder,
            ),
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )