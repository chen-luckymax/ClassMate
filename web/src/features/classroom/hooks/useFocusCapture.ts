import { useEffect, useRef, useState } from "react";
import { ApiError } from "../../../shared/api/http";
import { normalizeFocusText } from "../services/focusPick";
import { postFocusCapture, postScreenShot } from "../services/capture";
import { dataUrlToCanvas, fileToCanvas } from "../services/captureImage";

export type CaptureStage = "source" | "capturing" | "frame" | "recognizing" | "done" | "error";

const RECOGNIZE_FAIL = "没认出画面里的文字，可以重新截取、上传截图，或改用划词。";

/** State and async actions behind the screenshot-question modal. */
export function useFocusCapture(open: boolean, initialText: string, onConfirm: (text: string) => void) {
  const [frame, setFrame] = useState<HTMLCanvasElement | null>(null);
  const [stage, setStage] = useState<CaptureStage>("source");
  const [draft, setDraft] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const requestRef = useRef(0);

  useEffect(() => {
    if (open) {
      setDraft(initialText);
      setError("");
    }
  }, [open, initialText]);

  const reset = () => {
    requestRef.current += 1;
    setFrame(null);
    setStage("source");
    setDraft("");
    setWarnings([]);
    setError("");
    setBusy(false);
  };

  const loadFrame = (canvas: HTMLCanvasElement) => {
    setFrame(canvas);
    setError("");
    setStage("frame");
  };

  const reshoot = () => {
    requestRef.current += 1;
    setFrame(null);
    setError("");
    setBusy(false);
    setStage("source");
  };

  const pickDisplay = async () => {
    const requestId = ++requestRef.current;
    setBusy(true);
    setError("");
    // Hide the modal/backdrop *before* grabbing: the server captures the real
    // physical screen, so leaving the dialog up would photograph the dialog
    // itself and cover the video/notes the learner wants to ask about.
    setStage("capturing");
    try {
      await new Promise<void>((resolve) => {
        requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(resolve, 80)));
      });
      if (requestId !== requestRef.current) return;
      const result = await postScreenShot();
      if (requestId !== requestRef.current) return;
      if (!result.ok) {
        setFrame(null);
        setError(result.error || "本机截屏失败，请改用上传截图");
        setStage("error");
        return;
      }
      const canvas = await dataUrlToCanvas(result.image);
      if (requestId !== requestRef.current) return;
      loadFrame(canvas);
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setFrame(null);
      setError(err instanceof ApiError ? err.message : "本机截屏失败，请改用上传截图");
      setStage("error");
    } finally {
      if (requestId === requestRef.current) setBusy(false);
    }
  };

  const pickFile = async (file: File) => {
    const requestId = ++requestRef.current;
    try {
      const canvas = await fileToCanvas(file);
      if (requestId !== requestRef.current) return;
      loadFrame(canvas);
    } catch {
      if (requestId !== requestRef.current) return;
      setError(RECOGNIZE_FAIL);
      setStage("error");
    }
  };

  const recognize = async (image: string) => {
    const requestId = ++requestRef.current;
    setBusy(true);
    setStage("recognizing");
    setError("");
    try {
      const result = await postFocusCapture({ image });
      if (requestId !== requestRef.current) return;
      if (result.ok) {
        setDraft(result.text ?? "");
        setWarnings(result.warnings ?? []);
        setStage("done");
      } else {
        setError(result.error || RECOGNIZE_FAIL);
        setStage("error");
      }
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setError(err instanceof ApiError ? err.message : RECOGNIZE_FAIL);
      setStage("error");
    } finally {
      if (requestId === requestRef.current) setBusy(false);
    }
  };

  const confirmDraft = () => {
    const text = normalizeFocusText(draft);
    if (!text) return;
    onConfirm(text);
    reset();
  };

  return { frame, stage, draft, setDraft, warnings, error, busy, pickDisplay, pickFile, recognize, reshoot, reset, confirmDraft };
}