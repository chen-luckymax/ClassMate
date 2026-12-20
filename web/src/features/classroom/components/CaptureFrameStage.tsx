import { useRef, useState } from "react";
import type { SelectionRect } from "../services/captureImage";
import { cropCanvas, displayToNatural } from "../services/captureImage";

interface CaptureFrameStageProps {
  frame: HTMLCanvasElement;
  busy: boolean;
  onRecognize: (image: string) => void;
  onReshoot: () => void;
}

/** Frame preview with a drag-to-select crop box; coordinates stay in natural pixels. */
export function CaptureFrameStage({ frame, busy, onRecognize, onReshoot }: CaptureFrameStageProps) {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const startRef = useRef<{ x: number; y: number } | null>(null);
  const [selection, setSelection] = useState<SelectionRect | null>(null);

  const naturalWidth = frame.width;
  const naturalHeight = frame.height;

  const handlePointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (busy) return;
    startRef.current = { x: event.clientX, y: event.clientY };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handlePointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const start = startRef.current;
    const wrap = wrapRef.current;
    if (!start || !wrap) return;
    const rect = wrap.getBoundingClientRect();
    setSelection(
      displayToNatural(rect, start.x, start.y, event.clientX, event.clientY, naturalWidth, naturalHeight),
    );
  };

  const handlePointerUp = () => {
    startRef.current = null;
  };

  const handleRecognize = () => {
    const crop = cropCanvas(frame, selection);
    onRecognize(crop.toDataURL("image/png"));
  };

  const boxStyle = selection
    ? {
        left: `${(selection.x / naturalWidth) * 100}%`,
        top: `${(selection.y / naturalHeight) * 100}%`,
        width: `${(selection.w / naturalWidth) * 100}%`,
        height: `${(selection.h / naturalHeight) * 100}%`,
      }
    : null;

  return (
    <div className="capture-stage">
      <div
        ref={wrapRef}
        className="capture-frame-wrap"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
      >
        <img src={frame.toDataURL("image/png")} alt="待圈选的画面" draggable={false} />
        {boxStyle ? <div className="capture-sel" style={boxStyle} /> : null}
      </div>
      <div className="capture-actions">
        <button type="button" className="quick-btn" onClick={onReshoot} disabled={busy}>
          重新选图
        </button>
        <button type="button" className="quick-btn capture-primary" onClick={handleRecognize} disabled={busy}>
          {selection ? "识别选中区域" : "识别整张画面"}
        </button>
      </div>
    </div>
  );
}
