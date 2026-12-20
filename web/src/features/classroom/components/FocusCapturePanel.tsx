import { X } from "lucide-react";
import { CaptureFrameStage } from "./CaptureFrameStage";
import { CaptureSourceStage } from "./CaptureSourceStage";
import { useFocusCapture } from "../hooks/useFocusCapture";

interface FocusCapturePanelProps {
  open: boolean;
  disabled: boolean;
  onSend: (image: string, question: string) => void;
  onClose: () => void;
}

/** Screenshot modal: capture/upload, make the learner drag a crop, send the crop directly. */
export function FocusCapturePanel({ open, disabled, onSend, onClose }: FocusCapturePanelProps) {
  const capture = useFocusCapture(open, onSend);
  const { frame, stage, question, setQuestion, error, busy } = capture;

  const handleClose = () => {
    capture.reset();
    onClose();
  };

  if (!open || stage === "capturing") return null;

  return (
    <div className="capture-backdrop" onClick={handleClose}>
      <section className="capture-panel" aria-label="截图提问" onClick={(event) => event.stopPropagation()}>
        <header className="capture-head">
          <b>截图提问</b>
          <button type="button" className="capture-close" aria-label="关闭" onClick={handleClose}>
            <X size={14} aria-hidden="true" />
          </button>
        </header>

        {stage === "source" || (stage === "error" && !frame) ? (
          <CaptureSourceStage
            disabled={disabled}
            busy={busy}
            error={stage === "error" ? error : ""}
            onPickDisplay={capture.pickDisplay}
            onPickFile={capture.pickFile}
          />
        ) : null}

        {stage === "frame" && frame ? (
          <CaptureFrameStage
            frame={frame}
            busy={busy}
            question={question}
            onQuestionChange={setQuestion}
            onSend={capture.send}
            onReshoot={capture.reshoot}
          />
        ) : null}
      </section>
    </div>
  );
}