import { request } from "../../../shared/api/http";
import type { FocusCaptureOut } from "../../../shared/api/types";

export interface CapturePayload {
  /** Cropped frame as a PNG data URL (base64 with prefix). */
  image: string;
  instruction?: string;
}

/** POST /api/v1/vision/focus: recognize visible text; the backend picks OCR/VLM. */
export function postFocusCapture(payload: CapturePayload): Promise<FocusCaptureOut> {
  return request<FocusCaptureOut>("/api/v1/vision/focus", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...payload, mode: "auto" }),
  });
}
