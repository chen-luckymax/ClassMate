"""HTTP primitives shared by API routers: envelopes, request IDs, SSE helpers."""

from __future__ import annotations

import asyncio
import json
import re
import secrets
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from ..core import Database, ValidationError, latest_event_id, list_events
from .schemas import ErrorEnvelope

API_VERSION = "1"
API_STAGE = "b4"
_RID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_LOOPBACK_RE = re.compile(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.IGNORECASE)
# Browser extensions (MV3 service worker) have a chrome-extension:// origin; the
# API request still has to carry the local access token, so this only lets the
# extension caller through the Origin gate, never anonymous access.
_EXTENSION_ORIGIN_RE = re.compile(r"^chrome-extension://[a-p]{32}$", re.IGNORECASE)
PROTECTED_RESPONSES = {
    401: {"model": ErrorEnvelope, "description": "缺少或无效的访问令牌"},
    403: {"model": ErrorEnvelope, "description": "来源不被允许"},
    422: {"model": ErrorEnvelope, "description": "请求参数不合法"},
    500: {"model": ErrorEnvelope, "description": "服务器内部错误"},
}
# SSE routes use a text/event-stream response class, so error responses must
# explicitly keep their JSON ErrorEnvelope media type in OpenAPI.
STREAM_ERROR_RESPONSES = {
    code: {
        "description": spec["description"],
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorEnvelope"}}},
    }
    for code, spec in PROTECTED_RESPONSES.items()
}


class SSEStreamingResponse(StreamingResponse):
    """Streaming response whose OpenAPI media type is only text/event-stream."""

    media_type = "text/event-stream"


def request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", "")
    if rid:
        return str(rid)
    incoming = request.headers.get("x-request-id", "").strip()
    if _RID_RE.fullmatch(incoming):
        return incoming
    return "req_" + secrets.token_hex(6)


def assign_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", "")
    if rid:
        return str(rid)
    incoming = request.headers.get("x-request-id", "").strip()
    rid = incoming if _RID_RE.fullmatch(incoming) else "req_" + secrets.token_hex(6)
    request.state.request_id = rid
    return rid


def envelope(code: str, message: str, rid: str, details: Any = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        body["details"] = details
    body["request_id"] = rid
    return {"error": body}


def origin_allowed(origin: str | None) -> bool:
    if not origin:
        return True
    clean = origin.strip()
    return bool(_LOOPBACK_RE.fullmatch(clean) or _EXTENSION_ORIGIN_RE.fullmatch(clean))


def parse_nonneg_int(value: Any, name: str) -> int:
    if value is None or str(value).strip() == "":
        return 0
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} 必须是非负整数", details={name: value}) from exc
    if number < 0:
        raise ValidationError(f"{name} 必须是非负整数", details={name: value})
    return number


def resolve_after(after: str | None, last_event_id: str | None) -> int | None:
    if after not in (None, ""):
        raw: Any = after
    elif last_event_id not in (None, ""):
        raw = last_event_id
    else:
        return None
    return parse_nonneg_int(raw, "after")


def resolve_cursor(db: Database, after: str | None, last_event_id: str | None) -> int:
    parsed = resolve_after(after, last_event_id)
    if parsed is not None:
        return parsed
    with db.read() as conn:
        return latest_event_id(conn)


def read_events(db: Database, after: int, limit: int = 200) -> list[dict[str, Any]]:
    with db.read() as conn:
        return list_events(conn, after=after, limit=limit)


def extract_token(request: Request, *, allow_query: bool = False) -> str:
    header = request.headers.get("x-classmate-token", "").strip()
    if header:
        return header
    auth = request.headers.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    # <img src> cannot attach custom headers. Only image asset routes accept
    # the loopback token in the query string; everything else stays header-only.
    if allow_query:
        return str(request.query_params.get("token") or "").strip()
    return ""


def sse(event: str, data: Any) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return f"event: {event}\ndata: {payload}\n\n"


async def event_stream(request: Request, db: Database, *, after: int, poll: float, heartbeat: float):
    last = after
    idle = 0.0
    yield "retry: 1500\n\n"
    try:
        while True:
            if await request.is_disconnected():
                break
            events = await asyncio.to_thread(read_events, db, last, 200)
            if events:
                for event in events:
                    last = max(last, int(event["id"]))
                    data = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                    yield f"id: {event['id']}\nevent: {event['type']}\ndata: {data}\n\n"
                idle = 0.0
            else:
                await asyncio.sleep(poll)
                idle += poll
                if idle >= heartbeat:
                    idle = 0.0
                    yield ": heartbeat\n\n"
    except asyncio.CancelledError:
        raise


def error_response(
    request: Request, status: int, code: str, message: str, details: Any = None
) -> JSONResponse:
    rid = request_id(request)
    return JSONResponse(
        envelope(code, message, rid, details),
        status_code=status,
        headers={"X-Request-ID": rid},
    )