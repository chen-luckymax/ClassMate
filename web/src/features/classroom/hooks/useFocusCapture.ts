import { useEffect, useRef, useState } from "react";
import { ApiError } from "../../../shared/api/http";
import { postScreenShot } from "../services/capture";
import { afterPaint, decodeViewportShot } from "../services/captureFrame";
import { fileToCanvas } from "../services/captureImage";

export type CaptureStage = "capturing" | "frame" | "error";

/** Immediate capturing feedback → hide prompt → server grab → crop to page viewport → drag-select. */
export function useFocusCapture(
  open: boolean,
  onSend: (image: string, question: string) => void,
  onCancel?: () => void,
) {
  const [frame, setFrame] = useState<HTMLCanvasElement | null>(null);
  const [stage, setStage] = useState<CaptureStage>("capturing");
  const [grabbing, setGrabbing] = useState(false);
  const [question, setQuestion] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const requestRef = useRef(0);
  const autoStartedRef = useRef(false);
  const prevOverflowRef = useRef<string | null>(null);

  const cancelCurrent = () => {
    requestRef.current += 1;
    autoStartedRef.current = false;
    setFrame(null);
    setStage("capturing");
    setGrabbing(false);
    setQuestion("");
    setError("");
    setBusy(false);
  };

  const pickDisplay = async () => {
    const requestId = ++requestRef.current;
    setBusy(true);
    setError("");
    setFrame(null);
    setGrabbing(false);
    // Visible immediately: the learner sees the click registered and can cancel.
    setStage("capturing");
    try {
      await afterPaint(120);
      if (requestId !== requestRef.current) return;
      // Hide the prompt before grabbing: the server captures the physical screen.
      setGrabbing(true);
      await afterPaint(80);
      if (requestId !== requestRef.current) return;
      const result = await postScreenShot();
      if (requestId !== requestRef.current) return;
      if (!result.ok) {
        setFrame(null);
        setError(result.error || "本机截屏失败，请改用上传截图");
        setGrabbing(false);
        setStage("error");
        return;
      }
      const canvas = await decodeViewportShot(result.image);
      if (requestId !== requestRef.current) return;
      setFrame(canvas);
      setError("");
      setGrabbing(false);
      setStage("frame");
    } catch (err) {
      if (requestId !== requestRef.current) return;
      setFrame(null);
      setError(err instanceof ApiError ? err.message : "本机截屏失败，请改用上传截图");
      setGrabbing(false);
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
      setGrabbing(false);
      setQuestion("");
      setError("");
      setBusy(false);
      if (prevOverflowRef.current !== null) {
        document.body.style.overflow = prevOverflowRef.current;
        prevOverflowRef.current = null;
      }
      return;
    }
    // Lock scrolling before grabbing so the captured page width matches the overlay.
    if (prevOverflowRef.current === null) {
      prevOverflowRef.current = document.body.style.overflow;
      document.body.style.overflow = "hidden";
    }
    if (autoStartedRef.current) return;
    autoStartedRef.current = true;
    setQuestion("");
    void pickDisplay();
    // pickDisplay only touches refs/state setters; starting once per open is intended.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      cancelCurrent();
      onCancel?.();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, onCancel]);

  useEffect(() => () => {
    if (prevOverflowRef.current !== null) {
      document.body.style.overflow = prevOverflowRef.current;
      prevOverflowRef.current = null;
    }
  }, []);

  const reset = cancelCurrent;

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
      setGrabbing(false);
      setStage("frame");
    } catch {
      if (requestId !== requestRef.current) return;
      setError("这张图读不出来，换一张截图试试");
      setGrabbing(false);
      setStage("error");
    }
  };

  const send = (image: string) => {
    const asked = question.trim();
    onSend(image, asked);
    reset();
  };

  return { frame, stage, grabbing, question, setQuestion, error, busy, pickDisplay, pickFile, send, reshoot, reset };
}