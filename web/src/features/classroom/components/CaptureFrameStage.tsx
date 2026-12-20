import { useRef, useState } from "react";
import type { SelectionRect } from "../services/captureImage";
import { cropCanvas, displayToNatural } from "../services/captureImage";

interface CaptureFrameStageProps {
  frame: HTMLCanvasElement;
  busy: boolean;
  question: string;
  onQuestionChange: (value: string) => void;
  onSend: (image: string) => void;
  onReshoot: () => void;
}

/** Full screenshot preview; the learner MUST drag a crop box before sending. */
export function CaptureFrameStage({ frame, busy, question, onQuestionChange, onSend, onReshoot }: CaptureFrameStageProps) {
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

  const hasSelection = Boolean(selection && selection.w >= 6 && selection.h >= 6);

  const handleSend = () => {
    if (!hasSelection) return;
    const crop = cropCanvas(frame, selection);
    onSend(crop.toDataURL("image/png"));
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
      <p className="capture-hint">在图上拖框圈出你不懂的那一小块，只会把小页要看的那块发过去，由你决定范围。</p>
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
      <input
        className="capture-question"
        value={question}
        maxLength={200}
        onChange={(event) => onQuestionChange(event.target.value)}
        placeholder="想问这块什么？（可不填，小页会直接看图讲这块）"
        disabled={busy}
      />
      <div className="capture-actions">
        <button type="button" className="quick-btn" onClick={onReshoot} disabled={busy}>
          重新选图
        </button>
        <button type="button" className="quick-btn capture-primary" onClick={handleSend} disabled={busy || !hasSelection}>
          {hasSelection ? "就这块问小页" : "先拖框圈出不懂的一块"}
        </button>
      </div>
    </div>
  );
}
