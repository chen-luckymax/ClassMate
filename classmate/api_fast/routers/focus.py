"""Screen-capture focus endpoint: OCR/VLM transcription of a cropped frame.

Auth is the global loopback-token guard installed in ``guards.py``; this router
does not repeat the check. The recognition rules live in ``classmate.focus_capture``
so they can be exercised by unit tests without going through HTTP.
"""

from __future__ import annotations

from fastapi import FastAPI

from ...focus_capture import capture_focus
from ..http import PROTECTED_RESPONSES
from ..schemas import FocusCaptureOut, FocusCaptureRequest


def register_focus_routes(app: FastAPI, resolve_runtime) -> None:
    @app.post(
        "/api/v1/vision/focus",
        response_model=FocusCaptureOut,
        responses=PROTECTED_RESPONSES,
    )
    def vision_focus(payload: FocusCaptureRequest) -> FocusCaptureOut:
        settings, _, _ = resolve_runtime()
        result = capture_focus(settings, payload.image, payload.mode, payload.instruction)
        return FocusCaptureOut(**result)
