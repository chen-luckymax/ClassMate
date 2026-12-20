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