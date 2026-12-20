import { useRef } from "react";
import { CaptureOverlay } from "./CaptureOverlay";
import { useFocusCapture } from "../hooks/useFocusCapture";

interface FocusCapturePanelProps {
  open: boolean;
  disabled: boolean;
  onSend: (image: string, question: string) => void;
  onClose: () => void;
}

/**
 * Screenshot-to-ask: clicking "截图" grabs the screen immediately and opens a
 * full-viewport overlay where the learner drags their own crop. No small
 * preview dialog, no automatic whole-page crop, no OCR text round-trip.
 */
export function FocusCapturePanel({ open, disabled, onSend, onClose }: FocusCapturePanelProps) {
  const capture = useFocusCapture(open, onSend);
  const { frame, stage, question, setQuestion, error, busy } = capture;
  const fileRef = useRef<HTMLInputElement | null>(null);

  const handleClose = () => {
    capture.reset();
    onClose();
  };

  if (!open) return null;
  if (stage === "capturing") return null;

  if (stage === "error" || !frame) {
    return (
      <div className="capture-overlay capture-error-layer" role="dialog" aria-modal="true" aria-label="截图失败">
        <div className="capture-error-card">
          <b>这次没截到屏幕</b>
          <p>{error || "本机截屏失败，可以重试或上传一张图片。"}</p>
          <div className="capture-error-actions">
            <button type="button" className="btn btn-primary" onClick={() => void capture.pickDisplay()}>
              重新截图
            </button>
            <button type="button" className="btn btn-ghost" onClick={() => fileRef.current?.click()}>
              上传图片
            </button>
            <button type="button" className="btn btn-ghost" onClick={handleClose}>
              取消
            </button>
          </div>
          <input
            ref={fileRef}
            type="file"
            accept="image/*"
            hidden
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = "";
              if (file) void capture.pickFile(file);
            }}
          />
        </div>
      </div>
    );
  }

  return (
    <CaptureOverlay
      frame={frame}
      busy={busy}
      disabled={disabled}
      question={question}
      onQuestionChange={setQuestion}
      onSend={capture.send}
      onReshoot={capture.reshoot}
      onCancel={handleClose}
    />
  );
}