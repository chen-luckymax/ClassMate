"""Core B1 resource routes: health, jobs, events, today, preferences, ingestion, sources."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse

from ...core import Database
from ...ingestion import create_ingestion_job, resolve_idempotency_key, validate_source
from ...jobs import JobNotFoundError, JobRepository
from ...library import get_note, get_preferences, get_today, list_courses, patch_preferences, resolve_run_asset
from ...sources import resolve_and_store_source
from ..http import (
    API_STAGE,
    API_VERSION,
    PROTECTED_RESPONSES,
    event_stream,
    resolve_cursor,
)
from ..schemas import (
    CoursesOut,
    HealthResponse,
    IngestionRequest,
    JobOut,
    JobsListOut,
    NoteOut,
    PreferencesOut,
    SourceResolveOut,
    SourceResolveRequest,
    TodayOut,
)


def health_payload(app: FastAPI) -> dict[str, Any]:
    database: Database | None = getattr(app.state, "db", None)
    db_ok = True
    version = 0
    db_path = getattr(database, "path", None) if database is not None else None
    if database is None or db_path is None or not Path(db_path).is_file():
        db_ok = False
    else:
        try:
            # Read-only URI: health probes must not create a DB/WAL file or
            # mutate busy_timeout/journal mode.
            uri = Path(db_path).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=2.0)
            try:
                conn.execute("SELECT 1").fetchone()
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            finally:
                conn.close()
        except Exception:
            db_ok = False
    worker_enabled = bool(getattr(app.state, "worker_enabled", False))
    runtime = getattr(app.state, "worker", None)
    worker_running = bool(runtime is not None and runtime.is_running)
    worker_info = {
        "enabled": worker_enabled,
        "running": worker_running,
        "last_error": getattr(runtime, "last_error", None) if runtime is not None else None,
    }
    healthy = db_ok and (not worker_enabled or worker_running)
    return {
        "status": "ok" if healthy else "degraded",
        "api_version": API_VERSION,
        "stage": API_STAGE,
        "db": {"ok": db_ok, "schema_version": version},
        "worker": worker_info,
    }


def register_core_routes(app: FastAPI, resolve_runtime) -> None:
    @app.get("/api/v1/health", response_model=HealthResponse)
    def health():
        return health_payload(app)

    @app.get("/api/v1/jobs", response_model=JobsListOut, responses=PROTECTED_RESPONSES)
    def jobs_list(status: str | None = Query(default=None), limit: int = Query(default=50, ge=1, le=500)):
        _, active_db, _ = resolve_runtime()
        repo = JobRepository(active_db)
        jobs = repo.list(status=status, limit=limit)
        return {"jobs": [job.to_dict() for job in jobs], "status": status, "limit": limit}

    @app.get("/api/v1/jobs/{job_id}", response_model=JobOut, responses=PROTECTED_RESPONSES)
    def job_get(job_id: str):
        _, active_db, _ = resolve_runtime()
        try:
            job = JobRepository(active_db).get(job_id)
        except JobNotFoundError:
            raise
        return job.to_dict()

    @app.get("/api/v1/events", responses=PROTECTED_RESPONSES)
    async def events(request: Request, after: str | None = Query(default=None)):
        _, active_db, _ = resolve_runtime()
        cursor = await asyncio.to_thread(
            resolve_cursor,
            active_db,
            after,
            request.headers.get("last-event-id"),
        )
        stream = event_stream(
            request,
            active_db,
            after=cursor,
            poll=float(app.state.sse_poll),
            heartbeat=float(app.state.sse_heartbeat),
        )
        return StreamingResponse(
            stream,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/v1/today", response_model=TodayOut, responses=PROTECTED_RESPONSES)
    def today():
        active_settings, active_db, _ = resolve_runtime()
        return get_today(active_settings, active_db)

    @app.get("/api/v1/courses", response_model=CoursesOut, responses=PROTECTED_RESPONSES)
    def courses():
        active_settings, active_db, _ = resolve_runtime()
        items = list_courses(active_settings, active_db)
        return {"courses": items}

    @app.get("/api/v1/notes/{media_id}", response_model=NoteOut, responses=PROTECTED_RESPONSES)
    def note(media_id: str):
        active_settings, active_db, _ = resolve_runtime()
        return get_note(active_settings, active_db, media_id)

    @app.get(
        "/api/v1/runs/{run_id}/assets/{asset_path:path}",
        response_class=FileResponse,
        responses=PROTECTED_RESPONSES,
    )
    def run_asset(run_id: str, asset_path: str):
        active_settings, _, _ = resolve_runtime()
        path = resolve_run_asset(active_settings, run_id, asset_path)
        return FileResponse(path, headers={"Cache-Control": "private, max-age=60"})

    @app.get("/api/v1/learner/preferences", response_model=PreferencesOut, responses=PROTECTED_RESPONSES)
    def preferences_get():
        active_settings, active_db, _ = resolve_runtime()
        return get_preferences(active_settings, active_db)

    @app.patch("/api/v1/learner/preferences", response_model=PreferencesOut, responses=PROTECTED_RESPONSES)
    def preferences_patch(payload: dict[str, Any]):
        active_settings, active_db, _ = resolve_runtime()
        return patch_preferences(active_settings, active_db, payload)

    @app.post("/api/v1/ingestions", response_model=JobOut, status_code=202, responses=PROTECTED_RESPONSES)
    def ingestions(payload: IngestionRequest, request: Request, response: Response):
        _, active_db, _ = resolve_runtime()
        source = validate_source(payload.source)
        key = resolve_idempotency_key(request.headers.get("idempotency-key"), payload.idempotency_key)
        job = create_ingestion_job(
            active_db,
            source=source,
            mode=payload.mode,
            idempotency_key=key,
            scenario=payload.scenario,
        )
        response.headers["Location"] = f"/api/v1/jobs/{job.id}"
        return job.to_dict()

    @app.post("/api/v1/sources/resolve", response_model=SourceResolveOut, responses=PROTECTED_RESPONSES)
    def sources_resolve(payload: SourceResolveRequest):
        active_settings, active_db, _ = resolve_runtime()
        source = validate_source(payload.source)
        return resolve_and_store_source(
            active_db,
            source,
            metadata=payload.metadata,
            allowed_roots=[active_settings.root, active_settings.data_dir],
        )