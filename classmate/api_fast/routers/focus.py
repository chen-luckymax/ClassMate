"""Screen-capture focus endpoint: OCR/VLM transcription of a cropped frame.

Auth is the global loopback-token guard installed in ``guards.py``; this router
does not repeat the check. The recognition rules live in ``classmate.focus_capture``
so they can be exercised by unit tests without going through HTTP.
"""

from __future__ import annotations

from fastapi import FastAPI

from ...core import ClassMateError
from ...focus_capture import capture_focus
from ...screen_shot import grab_screen_data_url
from ..http import PROTECTED_RESPONSES
from ..schemas import FocusCaptureOut, FocusCaptureRequest, ScreenShotOut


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

    @app.post(
        "/api/v1/vision/screenshot",
        response_model=ScreenShotOut,
        responses=PROTECTED_RESPONSES,
    )
    def vision_screenshot() -> ScreenShotOut:
        """Grab the full screen on the local machine; no ``getDisplayMedia`` picker.

        A failed grab returns ``ok=False`` with a readable reason instead of a
        500, so the frontend can keep the upload-image fallback on screen.
        """
        try:
            image = grab_screen_data_url()
        except ClassMateError as exc:
            return ScreenShotOut(ok=False, error=exc.message)
        return ScreenShotOut(ok=True, image=image)
