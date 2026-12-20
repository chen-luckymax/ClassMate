import { X } from "lucide-react";
import { CaptureFrameStage } from "./CaptureFrameStage";
import { CaptureResultStage } from "./CaptureResultStage";
import { CaptureSourceStage } from "./CaptureSourceStage";
import { useFocusCapture } from "../hooks/useFocusCapture";

interface FocusCapturePanelProps {
  open: boolean;
  disabled: boolean;
  initialText: string;
  onConfirm: (text: string) => void;
  onClose: () => void;
}

/** Screenshot modal: grab a frame, crop it, read visible text, confirm/edit. */
export function FocusCapturePanel({ open, disabled, initialText, onConfirm, onClose }: FocusCapturePanelProps) {
  const capture = useFocusCapture(open, initialText, onConfirm);
  const { frame, stage, draft, warnings, error, busy } = capture;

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
          <CaptureFrameStage frame={frame} busy={busy} onRecognize={capture.recognize} onReshoot={capture.reshoot} />
        ) : null}

        {stage === "recognizing" ? <p className="capture-hint">正在读取截图里的文字…</p> : null}

        {(stage === "done" || stage === "error") && frame ? (
          <CaptureResultStage
            ok={stage === "done"}
            error={error}
            draft={draft}
            warnings={warnings}
            busy={busy}
            onChangeDraft={capture.setDraft}
            onRetry={capture.reshoot}
            onConfirm={capture.confirmDraft}
          />
        ) : null}
      </section>
    </div>
  );
}