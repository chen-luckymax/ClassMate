import { request } from "../../../shared/api/http";
import type { FocusCaptureOut } from "../../../shared/api/types";

export interface CapturePayload {
  /** Cropped frame as a PNG data URL (base64 with prefix). */
  image: string;
  instruction?: string;
}

/** Local full-screen capture result: JPEG data URL or a readable failure. */
export interface ScreenShotOut {
  ok: boolean;
  image: string;
  error: string;
}

/** POST /api/v1/vision/focus: recognize visible text; the backend picks OCR/VLM. */
export function postFocusCapture(payload: CapturePayload): Promise<FocusCaptureOut> {
  return request<FocusCaptureOut>("/api/v1/vision/focus", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, mode: "auto" }),
  });
}

/**
 * POST /api/v1/vision/screenshot: grab the whole screen on the local machine.
 * No browser ``getDisplayMedia`` picker is involved; a failure comes back as
 * ``ok=false`` with a readable reason so the upload-image fallback stays up.
 */
export function postScreenShot(): Promise<ScreenShotOut> {
  return request<ScreenShotOut>("/api/v1/vision/screenshot", { method: "POST" });
}
