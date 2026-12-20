import { cropCanvas, dataUrlToCanvas } from "./captureImage";
import { readViewportMetrics, viewportCropRect } from "./captureGeometry";

/** Wait for React to commit a render, the browser to paint it, then pause. */
export function afterPaint(ms: number): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(resolve, ms)));
  });
}

/**
 * Decode the desktop screenshot and keep only the browser page viewport so the
 * learner sees their own page at 1:1 instead of a shrunken whole-desktop shot.
 * Falls back to the full frame when window metrics do not fit (headless/automation).
 */
export async function decodeViewportShot(dataUrl: string): Promise<HTMLCanvasElement> {
  const full = await dataUrlToCanvas(dataUrl);
  const rect = viewportCropRect(full.width, full.height, readViewportMetrics());
  return rect ? cropCanvas(full, rect) : full;
}