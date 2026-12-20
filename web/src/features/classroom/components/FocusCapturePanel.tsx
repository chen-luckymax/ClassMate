import { useRef } from "react";
import { createPortal } from "react-dom";
import { CaptureOverlay } from "./CaptureOverlay";
import { useFocusCapture } from "../hooks/useFocusCapture";

interface FocusCapturePanelProps {
  open: boolean;
  disabled: boolean;
  onSend: (image: string, question: string) => void;
  onClose: () => void;
}

/**
 * Screenshot-to-ask: clicking "截图" shows immediate capturing feedback, grabs
 * the screen, crops it to the browser viewport and opens a full-viewport
 * overlay where the learner drags their own crop. Rendered through a portal so
 * the sticky classroom rail / top bar can never cover it or steal its Escape.
 */
export function FocusCapturePanel({ open, disabled, onSend, onClose }: FocusCapturePanelProps) {
  const capture = useFocusCapture(open, onSend, onClose);
  const { frame, stage, grabbing, question, setQuestion, error, busy } = capture;
  const fileRef = useRef<HTMLInputElement | null>(null);

  const handleClose = () => {
    capture.reset();
    onClose();
  };

  if (!open) return null;
  if (stage === "capturing" && grabbing) return null;

  if (stage === "capturing") {
    return createPortal(
      <div className="capture-capturing-layer" role="dialog" aria-modal="true" aria-label="正在截屏">
        <div className="capture-capturing-card">
          <span className="capture-spinner" aria-hidden="true" />
          <b>正在截屏…</b>
          <p>马上就好，截完由你自己拖框选要问的那块。</p>
          <button type="button" className="btn btn-ghost capture-cancel" onClick={handleClose}>
            取消截图
          </button>
        </div>
      </div>,
      document.body,
    );
  }

  if (stage === "error" || !frame) {
    return createPortal(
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
      </div>,
      document.body,
    );
  }

  return createPortal(
    <CaptureOverlay
      frame={frame}
      busy={busy}
      disabled={disabled}
      question={question}
      onQuestionChange={setQuestion}
      onSend={capture.send}
      onReshoot={capture.reshoot}
      onCancel={handleClose}
    />,
    document.body,
  );
}