"""Browser-extension presence beacon: report the watched video playhead.

The companion desktop controller already reads ``ui_state.json`` through
``desktop_runs.read_ui_t``. This route lets the browser extension (or any
local client) report the real HTML5 ``currentTime`` for a page whose URL
matches an existing run; it writes the same state file the controller reads,
so no second storage path is introduced.

Pages with no matching run still get a light ``watching`` snapshot
(``desktop_runs.read_watching`` / ``write_watching``): the controller uses it
only as meta context when no run is attached, and it never creates a run or
writes a per-run ``ui_state.json``.

Auth is installed as a global guard: every ``/api/v1/*`` route requires the
loopback token, so this router does not repeat the check.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

from ...config import Settings
from ...core import ClassMateError
from ...desktop_ingest import run_matches_url
from ...desktop_runs import load_runs, read_ui_t, read_watching, write_ui_t, write_watching
from ..http import PROTECTED_RESPONSES

# Keep this in step with ``read_ui_t``'s fresh window (20s). The controller
# decides live from ``source == "player" and fresh``; the beacon only writes
# state, it never overrides that judgement.
PRESENCE_FRESH_WINDOW_SECONDS = 20.0
_MAX_URL_LENGTH = 2048
_MAX_TITLE_LENGTH = 200
_MAX_RUN_ID_LENGTH = 128


class PresenceRequest(BaseModel):
    url: str = Field(..., max_length=_MAX_URL_LENGTH)
    # ``current_time`` is the extension field; ``time`` is accepted for older
    # clients. Either one must be non-negative; missing falls back to 0.0.
    current_time: float | None = Field(default=None, ge=0)
    time: float | None = Field(default=None, ge=0)
    playing: bool = False
    # Optional page title, capped so a long note title cannot blow up storage.
    title: str | None = Field(default=None, max_length=_MAX_TITLE_LENGTH)
    # Whether the page carries a visible / playable <video>. Older clients omit
    # it; the server then treats the beacon as an old client with a video.
    has_video: bool | None = None
    # Optional client-reported epoch seconds. The server uses its own clock for
    # freshness, so this is informational and only validated as non-negative.
    timestamp: float | None = Field(default=None, ge=0)
    run_id: str | None = Field(default=None, max_length=_MAX_RUN_ID_LENGTH)
    source: Literal["player"] = "player"


class PresenceOut(BaseModel):
    ok: bool
    # True when the beacon matched an existing run and wrote its ui_state.
    matched: bool = True
    reason: str | None = None
    run_id: str | None = None
    title: str = ""
    has_video: bool = True
    t: float = 0.0
    playing: bool = False
    source: str = "player"
    fresh: bool = False
    updated_at: str = ""


def _validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ClassMateError(
            "缺少视频链接", code="validation_error", status_code=422, details={"url": "empty"}
        )
    if len(cleaned) > _MAX_URL_LENGTH:
        raise ClassMateError(
            "视频链接过长", code="validation_error", status_code=422, details={"url": "too_long"}
        )
    scheme = cleaned.split("://", 1)[0].lower()
    if scheme not in {"http", "https"}:
        raise ClassMateError(
            "只支持 http/https 链接", code="validation_error", status_code=422, details={"url": "bad_scheme"}
        )
    return cleaned


def _resolve_run(settings: Settings, payload: PresenceRequest) -> dict[str, Any] | None:
    """Match the payload to an existing run, or reject an explicit unknown id."""
    runs = load_runs(settings)
    if payload.run_id:
        for run in runs:
            if run["run_id"] == payload.run_id:
                return run
        raise ClassMateError(
            "找不到对应的课程记录",
            code="validation_error",
            status_code=422,
            details={"run_id": payload.run_id},
        )
    for run in runs:
        if run_matches_url(run, payload.url):
            return run
    return None


def register_presence_routes(app: FastAPI, resolve_runtime) -> None:
    @app.post(
        "/api/v1/presence",
        response_model=PresenceOut,
        responses=PROTECTED_RESPONSES,
    )
    def presence(payload: PresenceRequest) -> PresenceOut:
        settings, _, _ = resolve_runtime()
        url = _validate_url(payload.url)
        playhead = (
            payload.current_time
            if payload.current_time is not None
            else (payload.time if payload.time is not None else 0.0)
        )
        title = (payload.title or "").strip()[:_MAX_TITLE_LENGTH]
        # Older clients do not send ``has_video``; default to a video beacon so
        # legacy behaviour (write the matched run's ui_state) is preserved.
        has_video = payload.has_video if payload.has_video is not None else True
        candidate = payload.model_copy(update={"url": url})
        matched = _resolve_run(settings, candidate)

        if has_video is False:
            # Text-note / home / search page: never touch any run's ui_state.
            # Record a negative watching frame so the controller can tell "no
            # video on this page" apart from "extension not reporting".
            watch = write_watching(
                settings,
                url=url,
                title=title,
                current_time=playhead,
                playing=False,
                has_video=False,
            )
            return PresenceOut(
                ok=True,
                matched=False,
                reason="watching",
                title=watch["title"],
                has_video=False,
                t=watch["current_time"],
                playing=False,
                source="player",
                fresh=watch["fresh"],
                updated_at=watch["received_at"],
            )

        if matched is None:
            # No existing run for this URL: stay graceful, record the watching
            # snapshot instead of creating a course or writing ui_state.
            watch = write_watching(
                settings,
                url=url,
                title=title,
                current_time=playhead,
                playing=payload.playing,
                has_video=has_video,
            )
            return PresenceOut(
                ok=True,
                matched=False,
                reason="watching",
                title=watch["title"],
                has_video=watch["has_video"],
                t=watch["current_time"],
                playing=watch["playing"],
                source="player",
                fresh=watch["fresh"],
                updated_at=watch["received_at"],
            )

        # Matched run: run state wins; watching must not override the run.
        write_ui_t(settings, matched["run_id"], playhead, source="player", playing=payload.playing)
        state = read_ui_t(settings, matched["run_id"])
        return PresenceOut(
            ok=True,
            matched=True,
            reason=None,
            run_id=matched["run_id"],
            title=title,
            has_video=has_video,
            t=state["t"],
            playing=state["playing"],
            source=state["source"],
            fresh=state["fresh"],
            updated_at=state["updated_at"],
        )
