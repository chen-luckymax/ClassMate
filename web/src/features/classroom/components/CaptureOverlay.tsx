import { useEffect, useMemo, useRef } from "react";
import { useCaptureSelection } from "../hooks/useCaptureSelection";

interface CaptureOverlayProps {
  frame: HTMLCanvasElement;
  busy: boolean;
  disabled: boolean;
  question: string;
  onQuestionChange: (value: string) => void;
  onSend: (image: string) => void;
  onReshoot: () => void;
  onCancel: () => void;
}

/**
 * Full-viewport screenshot overlay. The raw screenshot fills the viewport
 * (letterboxed, never shrunk into a dialog); the learner drags their own box
 * over exactly the part they don't understand. Only that crop is sent.
 */
export function CaptureOverlay({
  frame,
  busy,
  disabled,
  question,
  onQuestionChange,
  onSend,
  onReshoot,
  onCancel,
}: CaptureOverlayProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const imageUrl = useMemo(() => frame.toDataURL("image/png"), [frame]);
  const { fit, selected, dragging, boxStyle, onPointerDown, onPointerMove, onPointerUp, submit } =
    useCaptureSelection(frame, onSend);
  const canSend = selected && !busy && !disabled;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.preventDefault();
        onCancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);

  useEffect(() => {
    if (selected) requestAnimationFrame(() => inputRef.current?.focus());
  }, [selected]);

  return (
    <div
      className={`capture-overlay${dragging ? " is-dragging" : ""}`}
      role="dialog"
      aria-modal="true"
      aria-label="截图圈选提问"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
    >
      <img
        className="capture-shot"
        src={imageUrl}
        alt="当前屏幕截图"
        draggable={false}
        style={{ left: fit.left, top: fit.top, width: fit.width, height: fit.height }}
      />
      {selected && boxStyle ? (
        <div className="capture-selbox" style={boxStyle} aria-hidden="true" />
      ) : (
        <div className="capture-veil" aria-hidden="true" />
      )}

      <div className="capture-top" onPointerDown={(event) => event.stopPropagation()}>
        <span className="capture-top-hint">
          {selected ? "要调整？在图上重新拖一个框就行" : "按住鼠标左键，把不懂的那一块框出来"}
        </span>
        <button type="button" className="capture-top-cancel" onClick={onCancel}>
          取消 (Esc)
        </button>
      </div>

      <div className="capture-bar" onPointerDown={(event) => event.stopPropagation()}>
        {selected ? (
          <>
            <input
              ref={inputRef}
              className="capture-question-input"
              value={question}
              onChange={(event) => onQuestionChange(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && canSend) {
                  event.preventDefault();
                  submit();
                }
              }}
              placeholder="想问什么？（可不填，直接看图）"
              aria-label="对这块截图的问题（可选）"
            />
            <button type="button" className="btn btn-primary capture-send" disabled={!canSend} onClick={submit}>
              {busy ? "发送中…" : "就这块问小页"}
            </button>
          </>
        ) : (
          <span className="capture-bar-tip">拖框后这里会出现“就这块问小页”</span>
        )}
        <button type="button" className="capture-tool" onClick={onReshoot}>
          重新截图
        </button>
      </div>
    </div>
  );
}