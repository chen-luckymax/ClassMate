"""FastAPI assembly: lazy runtime, lifespan worker, guards and resource routers."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ..api import load_api_token
from ..config import Settings
from ..core import Database
from ..jobs import WorkerRuntime
from ..jobs.legacy_adapter import LegacyRunner
from ..legacy_import import ensure_legacy_imported
from ..tutor.service import build_llm_generator
from .guards import install_error_handlers, install_guards
from .http import (  # re-exported for tests and callers that inspect SSE helpers
    API_STAGE,
    API_VERSION,
    PROTECTED_RESPONSES,
    STREAM_ERROR_RESPONSES,
    SSEStreamingResponse,
    event_stream as _event_stream,
    resolve_after as _resolve_after,
    resolve_cursor as _resolve_cursor,
)
from .routers.chat import register_chat_routes
from .routers.core import register_core_routes
from .routers.focus import register_focus_routes
from .routers.presence import register_presence_routes
from .routers.review import register_review_routes
from .routers.retell import register_retell_routes
from .routers.study import register_study_routes
from .routers.tutor import register_tutor_routes

LOGGER = logging.getLogger("classmate.api_fast")


def create_app(
    settings: Settings | None = None,
    db: Database | None = None,
    *,
    token: str | None = None,
    auto_import: bool = True,
    sse_poll: float = 0.25,
    sse_heartbeat: float = 15.0,
    worker_enabled: bool = False,
    worker_runner: LegacyRunner | None = None,
    worker_poll_interval: float = 0.5,
) -> FastAPI:
    # Resolve settings/db/token lazily so importing ``classmate.api_fast`` (or
    # ``scripts/export_openapi.py``) never creates data directories or tokens.
    app_settings = settings
    database = db
    api_token = token

    def _resolve_runtime() -> tuple[Settings, Database, str]:
        nonlocal app_settings, database, api_token
        if app_settings is None:
            app_settings = Settings.from_env()
            app.state.settings = app_settings
        if database is None:
            database = Database.from_settings(app_settings)
            app.state.db = database
        if api_token is None:
            app_settings.data_dir.mkdir(parents=True, exist_ok=True)
            api_token = load_api_token(app_settings)
            app.state.token = api_token
        return app_settings, database, api_token

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        active_settings, active_db, _ = _resolve_runtime()
        active_db.initialize()
        if auto_import:
            try:
                ensure_legacy_imported(active_db, active_settings)
            except Exception:  # pragma: no cover - legacy import must not block API boot
                LOGGER.exception("legacy import failed during startup")
        worker: WorkerRuntime | None = None
        if worker_enabled:
            worker = WorkerRuntime(
                active_db,
                active_settings,
                runner=worker_runner,
                poll_interval=worker_poll_interval,
            )
            application.state.worker = worker
            worker.start()
        try:
            yield
        finally:
            if worker is not None:
                stopped = worker.stop(timeout=5.0)
                application.state.worker = None if stopped else worker
            try:
                from ..llm import close_shared_clients

                close_shared_clients()
            except Exception:  # pragma: no cover - shutdown must not raise
                LOGGER.debug("closing shared LLM clients failed", exc_info=True)

    app = FastAPI(
        title="ClassMate Local API",
        version="1.0.0",
        openapi_url="/api/v1/openapi.json",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = app_settings
    app.state.db = database
    app.state.token = api_token
    app.state.auto_import = auto_import
    app.state.sse_poll = max(0.02, float(sse_poll))
    app.state.sse_heartbeat = max(0.1, float(sse_heartbeat))
    app.state.worker_enabled = worker_enabled
    app.state.worker = None
    install_guards(app, _resolve_runtime)
    install_error_handlers(app)
    register_core_routes(app, _resolve_runtime)
    register_chat_routes(app, _resolve_runtime)
    register_focus_routes(app, _resolve_runtime)
    register_presence_routes(app, _resolve_runtime)
    register_tutor_routes(app, _resolve_runtime, build_llm_generator)
    register_review_routes(app, _resolve_runtime)
    register_retell_routes(app, _resolve_runtime, build_llm_generator)
    register_study_routes(app, _resolve_runtime)
    return app


app = create_app(worker_enabled=True)