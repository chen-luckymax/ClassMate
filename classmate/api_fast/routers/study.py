"""Study heartbeat and aggregated study statistics routes.

Auth is the global loopback-token guard installed in ``guards.py``; this router
does not repeat the check. Heartbeat seconds are clamped to 1..60 at the API
boundary; ``client_id`` + ``seq`` forms the idempotency (dedupe) key so a retried
report does not accumulate twice.
"""

from __future__ import annotations

from fastapi import FastAPI

from ...study_stats import get_study_stats, record_study
from ..http import PROTECTED_RESPONSES
from ..schemas import StudyHeartbeatOut, StudyHeartbeatRequest, StudyStatsOut

HEARTBEAT_MIN_SECONDS = 1.0
HEARTBEAT_MAX_SECONDS = 60.0


def register_study_routes(app: FastAPI, resolve_runtime) -> None:
    @app.post(
        "/api/v1/study/heartbeat",
        response_model=StudyHeartbeatOut,
        responses=PROTECTED_RESPONSES,
    )
    def study_heartbeat(payload: StudyHeartbeatRequest) -> StudyHeartbeatOut:
        _, db, _ = resolve_runtime()
        dedupe_key = ""
        if payload.client_id and payload.seq is not None:
            dedupe_key = f"{payload.client_id}:{payload.seq}"
        seconds = min(
            HEARTBEAT_MAX_SECONDS,
            max(HEARTBEAT_MIN_SECONDS, float(payload.seconds)),
        )
        record = record_study(
            db,
            seconds,
            payload.source,
            run_id=payload.run_id,
            dedupe_key=dedupe_key,
        )
        stats = get_study_stats(db)
        return StudyHeartbeatOut(
            ok=True,
            accepted_seconds=record["accepted_seconds"],
            today_minutes=stats["today_minutes"],
        )

    @app.get(
        "/api/v1/study/stats",
        response_model=StudyStatsOut,
        responses=PROTECTED_RESPONSES,
    )
    def study_stats() -> StudyStatsOut:
        _, db, _ = resolve_runtime()
        return StudyStatsOut(**get_study_stats(db))
