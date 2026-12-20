"""Request guards (auth, CORS, origin, request-id) and error handlers."""

from __future__ import annotations

import hmac
import logging
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..core import ClassMateError
from .http import assign_request_id, envelope, error_response, extract_token, origin_allowed, request_id
from .web_ui import spa_response

LOGGER = logging.getLogger("classmate.api_fast")


def install_guards(app: FastAPI, resolve_runtime) -> None:
    """Install request-id/auth, CORS and origin guards in a fixed order."""

    # Middleware order (built outermost -> innermost):
    # origin_guard -> CORSMiddleware -> request_guard -> routes.
    # request_guard is registered first; CORS is inserted before it; origin_guard
    # is registered last so it sits outside CORS and can return a JSON envelope
    # for disallowed-origin preflight requests instead of CORS plain text.
    @app.middleware("http")
    async def request_guard(request: Request, call_next):
        rid = assign_request_id(request)
        started = time.perf_counter()
        try:
            path = request.url.path
            is_api = path.startswith("/api/v1")
            exempt = path == "/api/v1/health"
            if is_api and not exempt and request.method != "OPTIONS":
                _, _, active_token = resolve_runtime()
                is_asset = path.startswith("/api/v1/runs/") and "/assets/" in path
                supplied = extract_token(request, allow_query=is_asset)
                if not supplied or not hmac.compare_digest(
                    supplied.encode("utf-8"), (active_token or "").encode("utf-8")
                ):
                    LOGGER.info(
                        "request unauthorized",
                        extra={
                            "event": "http_request",
                            "request_id": rid,
                            "method": request.method,
                            "path": path,
                            "status": 401,
                            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                        },
                    )
                    return JSONResponse(
                        envelope("unauthorized", "缺少或无效的访问令牌", rid),
                        status_code=401,
                        headers={"X-Request-ID": rid, "WWW-Authenticate": "Bearer"},
                    )
            response = await call_next(request)
            if response.status_code == 404 and request.method in {"GET", "HEAD"} and not (
                path == "/api" or path.startswith("/api/")
            ):
                settings, _, active_token = resolve_runtime()
                spa = spa_response(request, settings, active_token, path)
                if spa is not None:
                    response = spa
            response.headers["X-Request-ID"] = rid
            LOGGER.info(
                "request completed",
                extra={
                    "event": "http_request",
                    "request_id": rid,
                    "method": request.method,
                    "path": path,
                    "status": response.status_code,
                    "duration_ms": round((time.perf_counter() - started) * 1000, 2),
                },
            )
            return response
        except Exception:
            LOGGER.exception(
                "unhandled API error request_id=%s",
                rid,
                extra={"event": "http_error", "request_id": rid, "method": request.method, "path": request.url.path},
            )
            return error_response(request, 500, "internal_error", "服务器内部错误")

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=r"^(?:https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?|chrome-extension://[a-p]{32})$",
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["X-ClassMate-Token", "Authorization", "Content-Type", "Last-Event-ID", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )

    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        rid = assign_request_id(request)
        origin = request.headers.get("origin")
        if not origin_allowed(origin):
            return JSONResponse(
                envelope("forbidden_origin", "只允许本机回环来源访问", rid),
                status_code=403,
                headers={"X-Request-ID": rid},
            )
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ClassMateError)
    async def classmate_error_handler(request: Request, exc: ClassMateError):
        details: Any = jsonable_encoder(exc.details) if exc.details is not None else None
        return error_response(request, int(exc.status_code), str(exc.code), exc.message, details)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return error_response(request, 422, "validation_error", "请求参数不合法", jsonable_encoder(exc.errors()))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        code = "not_found" if int(exc.status_code) == 404 else "http_error"
        detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return error_response(request, int(exc.status_code), code, detail)

    @app.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception):
        LOGGER.exception("unhandled API error request_id=%s", request_id(request))
        return error_response(request, 500, "internal_error", "服务器内部错误")