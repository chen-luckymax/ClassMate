import { useEffect, useRef, useState } from "react";
import { ApiError } from "../../../shared/api/http";
import { postScreenShot } from "../services/capture";
import { dataUrlToCanvas, fileToCanvas } from "../services/captureImage";

export type CaptureStage = "capturing" | "frame" | "error";

/**
 * State and actions for screenshot-to-ask.
 *
 * Opening the panel immediately grabs the real screen (the panel stays hidden
 * while grabbing) and shows the shot full-viewport so the learner drags the
 * exact region they care about. There is no intermediate "pick source" modal.
 */
export function useFocusCapture(open: boolean, onSend: (image: string, question: string) => void) {
  const [frame, setFrame] = useState<HTMLCanvasElement | null>(null);
  const [stage, setStage] = useState<CaptureStage>("capturing");
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const requestRef = useRef(0);
  const autoStartedRef = useRef(false);

  const pickDisplay = async () => {
    const requestId = ++requestRef.current;
    setBusy(true);
    setError("");
    setFrame(null);
    // Hide the overlay *before* grabbing: the server captures the real
    // physical screen, so leaving the overlay up would photograph itself.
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
      setFrame(canvas);
      setError("");
      setStage("frame");
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setFrame(null);
      setError(err instanceof ApiError ? err.message : "本机截屏失败，请改用上传截图");
      setStage("error");
    } finally {
      if (requestId === requestRef.current) setBusy(false);
    }
  };

  useEffect(() => {
    if (!open) {
      autoStartedRef.current = false;
      requestRef.current += 1;
      setFrame(null);
      setStage("capturing");
      setQuestion("");
      setError("");
      setBusy(false);
      return;
    }
    if (autoStartedRef.current) return;
    autoStartedRef.current = true;
    setQuestion("");
    void pickDisplay();
    // pickDisplay only touches refs/state setters; starting once per open is intended.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const reset = () => {
    requestRef.current += 1;
    autoStartedRef.current = false;
    setFrame(null);
    setStage("capturing");
    setQuestion("");
    setError("");
    setBusy(false);
  };

  const reshoot = () => {
    void pickDisplay();
  };

  const pickFile = async (file: File) => {
    const requestId = ++requestRef.current;
    try {
      const canvas = await fileToCanvas(file);
      if (requestId !== requestRef.current) return;
      setFrame(canvas);
      setError("");
      setStage("frame");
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