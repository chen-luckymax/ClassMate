import { useEffect, useState } from "react";
import { X } from "lucide-react";
import { ApiError } from "../../../shared/api/http";
import { normalizeFocusText } from "../services/focusPick";
import { postFocusCapture } from "../services/capture";
import { fileToCanvas, grabDisplayFrame } from "../services/captureImage";
import { CaptureFrameStage } from "./CaptureFrameStage";
import { CaptureResultStage } from "./CaptureResultStage";
import { CaptureSourceStage } from "./CaptureSourceStage";

type Stage = "source" | "frame" | "recognizing" | "done" | "error";

interface FocusCapturePanelProps {
  open: boolean;
  disabled: boolean;
  initialText: string;
  onConfirm: (text: string) => void;
  onClose: () => void;
}

const CANCEL_MESSAGE = "已取消截屏，可以重新截取、上传截图，或改用划词";
const RECOGNIZE_FAIL = "没认出画面里的文字，可以重新截取、上传截图，或改用划词。";

/** Screenshot modal: grab a frame, crop it, read visible text, confirm/edit. */
export function FocusCapturePanel({ open, disabled, initialText, onConfirm, onClose }: FocusCapturePanelProps) {
  const [frame, setFrame] = useState<HTMLCanvasElement | null>(null);
  const [stage, setStage] = useState<Stage>("source");
  const [draft, setDraft] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setDraft(initialText);
      setError("");
    }
  }, [open, initialText]);

  const reset = () => {
    setFrame(null); setStage("source"); setDraft(""); setWarnings([]); setError(""); setBusy(false);
  };

  const handleClose = () => {
    reset();
    onClose();
  };

  const loadFrame = (canvas: HTMLCanvasElement) => {
    setFrame(canvas);
    setError("");
    setStage("frame");
  };

  const pickDisplay = async () => {
    try {
      loadFrame(await grabDisplayFrame());
    } catch (err) {
      const canceled = err instanceof DOMException && (err.name === "NotAllowedError" || err.name === "AbortError");
      setError(canceled ? CANCEL_MESSAGE : RECOGNIZE_FAIL);
      setStage("error");
    }
  };

  const pickFile = async (file: File) => {
    try {
      loadFrame(await fileToCanvas(file));
    } catch {
      setError(RECOGNIZE_FAIL);
      setStage("error");
    }
  };

  const recognize = async (image: string) => {
    setBusy(true);
    setStage("recognizing");
    setError("");
    try {
      const result = await postFocusCapture({ image });
      if (result.ok) {
        setDraft(result.text ?? "");
        setWarnings(result.warnings ?? []);
        setStage("done");
      } else {
        setError(result.error || RECOGNIZE_FAIL);
        setStage("error");
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : RECOGNIZE_FAIL);
      setStage("error");
    } finally {
      setBusy(false);
    }
  };

  const confirm = () => {
    const text = normalizeFocusText(draft);
    if (!text) return;
    onConfirm(text);
    reset();
  };

  if (!open) return null;

  return (
    <div className="capture-backdrop" onClick={handleClose}>
      <section className="capture-panel" aria-label="截图提问" onClick={(event) => event.stopPropagation()}>
        <header className="capture-head">
          <b>截图提问</b>
          <button type="button" className="capture-close" aria-label="关闭" onClick={handleClose}>
            <X size={14} aria-hidden="true" />
          </button>
        </header>

        {stage === "source" || stage === "error" ? (
          <CaptureSourceStage disabled={disabled} busy={busy} error={stage === "error" ? error : ""} onPickDisplay={pickDisplay} onPickFile={pickFile} />
        ) : null}

        {stage === "frame" && frame ? (
          <CaptureFrameStage frame={frame} busy={busy} onRecognize={recognize} onReshoot={() => setStage("source")} />
        ) : null}

        {stage === "recognizing" ? <p className="capture-hint">正在读取截图里的文字…</p> : null}

        {(stage === "done" || stage === "error") && frame ? (
          <CaptureResultStage
            ok={stage === "done"}
            error={error}
            draft={draft}
            warnings={warnings}
            busy={busy}
            onChangeDraft={setDraft}
            onRetry={() => setStage("frame")}
            onConfirm={confirm}
          />
        ) : null}
      </section>
    </div>
  );
}
