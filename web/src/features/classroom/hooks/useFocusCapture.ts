import { useEffect, useRef, useState } from "react";
import { ApiError } from "../../../shared/api/http";
import { postScreenShot } from "../services/capture";
import { dataUrlToCanvas, fileToCanvas } from "../services/captureImage";

export type CaptureStage = "source" | "capturing" | "frame" | "error";

/** State and actions for the screenshot modal: pick source, crop, send the crop. */
export function useFocusCapture(open: boolean, onSend: (image: string, question: string) => void) {
  const [frame, setFrame] = useState<HTMLCanvasElement | null>(null);
  const [stage, setStage] = useState<CaptureStage>("source");
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const requestRef = useRef(0);

  useEffect(() => {
    if (open) setError("");
  }, [open]);

  const reset = () => {
    requestRef.current += 1;
    setFrame(null);
    setStage("source");
    setQuestion("");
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
    // physical screen, so leaving the dialog up would photograph the dialog.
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
      setError("这张图读不出来，换一张截图试试");
      setStage("error");
    }
  };

  const send = (image: string) => {
    const asked = question.trim();
    onSend(image, asked);
    reset();
  };

  return { frame, stage, question, setQuestion, error, busy, pickDisplay, pickFile, send, reshoot, reset };
}