import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { cropCanvas, type SelectionRect } from "../services/captureImage";
import {
  clientToNatural,
  containRect,
  isUsableSelection,
  rectBetween,
  type FitRect,
} from "../services/captureGeometry";

/** Drag-to-select state for the full-viewport screenshot overlay. */
export function useCaptureSelection(frame: HTMLCanvasElement, onSend: (image: string) => void) {
  const startRef = useRef<{ x: number; y: number } | null>(null);
  const previousRef = useRef<SelectionRect | null>(null);
  const [fit, setFit] = useState<FitRect>(() =>
    containRect(
      frame.width,
      frame.height,
      document.documentElement.clientWidth || window.innerWidth,
      document.documentElement.clientHeight || window.innerHeight,
    ),
  );
  const [selection, setSelection] = useState<SelectionRect | null>(null);
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const refit = () => {
      const de = document.documentElement;
      setFit(
        containRect(
          frame.width,
          frame.height,
          de.clientWidth || window.innerWidth,
          de.clientHeight || window.innerHeight,
        ),
      );
    };
    // Hiding the page scrollbar widens the viewport; re-fit once after it goes.
    refit();
    window.addEventListener("resize", refit);
    return () => {
      document.body.style.overflow = previousOverflow;
      window.removeEventListener("resize", refit);
    };
  }, [frame]);

  const pointOf = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) =>
      clientToNatural(event.clientX, event.clientY, fit, frame.width, frame.height),
    [fit, frame],
  );

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    if ((event.target as HTMLElement).closest(".capture-bar, .capture-top")) return;
    previousRef.current = selection;
    startRef.current = pointOf(event);
    setDragging(true);
    setSelection(null);
    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
      // Pointer capture is best-effort; moves still arrive inside the overlay.
    }
  };

  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!startRef.current) return;
    setSelection(rectBetween(startRef.current, pointOf(event)));
  };

  const onPointerUp = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!startRef.current) return;
    startRef.current = null;
    setDragging(false);
    try {
      event.currentTarget.releasePointerCapture(event.pointerId);
    } catch {
      // Already released.
    }
    setSelection((current) => (isUsableSelection(current) ? current : previousRef.current));
  };

  const selected = isUsableSelection(selection);

  const boxStyle = useMemo(() => {
    if (!selected || !selection) return undefined;
    return {
      left: fit.left + (selection.x / frame.width) * fit.width,
      top: fit.top + (selection.y / frame.height) * fit.height,
      width: (selection.w / frame.width) * fit.width,
      height: (selection.h / frame.height) * fit.height,
    };
  }, [selected, selection, fit, frame]);

  const submit = () => {
    if (!selected || !selection) return;
    const cropped = cropCanvas(frame, selection);
    try {
      onSend(cropped.toDataURL("image/png"));
    } catch {
      // toDataURL can only fail on an empty canvas; keep the overlay open.
    }
  };

  return { fit, selected, dragging, boxStyle, onPointerDown, onPointerMove, onPointerUp, submit };
}