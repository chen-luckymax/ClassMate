import type { SelectionRect } from "./captureImage";

export interface FitRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

export const MIN_CAPTURE_SELECTION = 6;

/** Letterbox the shot inside the visible viewport without cropping it. */
export function containRect(
  frameWidth: number,
  frameHeight: number,
  viewportWidth: number,
  viewportHeight: number,
): FitRect {
  const ratio = frameWidth / Math.max(1, frameHeight);
  const viewRatio = viewportWidth / Math.max(1, viewportHeight);
  if (ratio > viewRatio) {
    const height = viewportWidth / ratio;
    return { left: 0, top: (viewportHeight - height) / 2, width: viewportWidth, height };
  }
  const width = viewportHeight * ratio;
  return { left: (viewportWidth - width) / 2, top: 0, width, height: viewportHeight };
}

export function clientToNatural(
  clientX: number,
  clientY: number,
  fit: FitRect,
  frameWidth: number,
  frameHeight: number,
): { x: number; y: number } {
  return {
    x: Math.min(frameWidth, Math.max(0, ((clientX - fit.left) / Math.max(1, fit.width)) * frameWidth)),
    y: Math.min(frameHeight, Math.max(0, ((clientY - fit.top) / Math.max(1, fit.height)) * frameHeight)),
  };
}

export function rectBetween(
  start: { x: number; y: number },
  end: { x: number; y: number },
): SelectionRect {
  return {
    x: Math.round(Math.min(start.x, end.x)),
    y: Math.round(Math.min(start.y, end.y)),
    w: Math.round(Math.abs(end.x - start.x)),
    h: Math.round(Math.abs(end.y - start.y)),
  };
}

export function isUsableSelection(selection: SelectionRect | null): selection is SelectionRect {
  return Boolean(selection && selection.w >= MIN_CAPTURE_SELECTION && selection.h >= MIN_CAPTURE_SELECTION);
}

/** Window/screen geometry (all CSS pixels, as Chrome reports them). */
export interface ViewportMetrics {
  screenX: number;
  screenY: number;
  outerWidth: number;
  outerHeight: number;
  innerWidth: number;
  innerHeight: number;
  screenWidth: number;
  screenHeight: number;
}

export function readViewportMetrics(): ViewportMetrics {
  const de = document.documentElement;
  return {
    screenX: window.screenX,
    screenY: window.screenY,
    outerWidth: window.outerWidth,
    outerHeight: window.outerHeight,
    innerWidth: window.innerWidth || de.clientWidth,
    innerHeight: window.innerHeight || de.clientHeight,
    screenWidth: window.screen.width,
    screenHeight: window.screen.height,
  };
}

/**
 * Locate the browser page viewport inside a full-desktop capture, in the
 * capture's natural pixels. Returning null means the geometry does not fit the
 * captured screen (headless/automation, unusual multi-monitor origin, stale
 * metrics); callers then keep the full frame instead of cropping blindly.
 *
 * Chrome on Windows: ``screenX`` is the left edge of the outer window,
 * ``outerHeight - innerHeight`` is the top chrome + bottom border, and
 * ``screen.width/height`` maps the CSS desktop onto the captured image.
 */
export function viewportCropRect(
  canvasWidth: number,
  canvasHeight: number,
  metrics: ViewportMetrics,
): SelectionRect | null {
  const m = metrics;
  if (canvasWidth < 100 || canvasHeight < 100) return null;
  if (![m.screenX, m.screenY, m.outerWidth, m.outerHeight, m.innerWidth, m.innerHeight, m.screenWidth, m.screenHeight]
    .every((value) => Number.isFinite(value))) return null;
  if (m.screenWidth <= 0 || m.screenHeight <= 0 || m.innerWidth <= 0 || m.innerHeight <= 0) return null;
  if (m.outerWidth < m.innerWidth - 1 || m.outerHeight < m.innerHeight - 1) return null;

  const border = Math.max(0, m.outerWidth - m.innerWidth);
  const left = m.screenX + border / 2;
  const top = m.screenY + Math.max(0, m.outerHeight - m.innerHeight);
  // The viewport's top-left corner must sit on the captured desktop. The right
  // or bottom edge may legitimately run slightly past the screen (Windows lets
  // a window hang over the taskbar or another monitor), so clamp instead of
  // discarding the whole crop and showing a full-desktop picture.
  const tolerance = 3;
  if (left < -tolerance || top < -tolerance) return null;
  if (left >= m.screenWidth - 40 || top >= m.screenHeight - 40) return null;

  const scaleX = canvasWidth / m.screenWidth;
  const scaleY = canvasHeight / m.screenHeight;
  const x = Math.max(0, Math.round(left * scaleX));
  const y = Math.max(0, Math.round(top * scaleY));
  const w = Math.min(canvasWidth - x, Math.round(m.innerWidth * scaleX));
  const h = Math.min(canvasHeight - y, Math.round(m.innerHeight * scaleY));
  if (w < 120 || h < 120) return null;
  return { x, y, w, h };
}