import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, createIngestion, fetchJob, type IngestionScenario, type Job } from "../../../shared/api/client";

const ACTIVE_STATUSES = new Set(["queued", "pending", "running"]);

function errorText(err: unknown): string {
  if (err instanceof ApiError) {
    return err.code && err.code !== "http_error" ? `${err.message}（${err.code}）` : err.message;
  }
  return err instanceof Error ? err.message : "任务提交失败，请稍后再试。";
}

function jobErrorText(job: Job): string {
  const raw = job.error as Record<string, unknown> | undefined;
  const message = typeof raw?.message === "string" && raw.message ? raw.message : "处理失败，请换一种方式再试。";
  return message;
}

interface UseIngestionOptions {
  onDone: () => void;
  onClose: () => void;
}

export function useIngestionJob({ onDone, onClose }: UseIngestionOptions) {
  const [source, setSource] = useState("");
  const [mode, setMode] = useState<"run" | "quick">("quick");
  const [scenario, setScenario] = useState<IngestionScenario>("general");
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const timerRef = useRef<number | null>(null);
  const failuresRef = useRef(0);

  const stopPolling = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  useEffect(() => stopPolling, [stopPolling]);

  const poll = useCallback(
    async (jobId: string) => {
      try {
        const next = await fetchJob(jobId);
        failuresRef.current = 0;
        setJob(next);
        if (ACTIVE_STATUSES.has(next.status)) {
          timerRef.current = window.setTimeout(() => void poll(jobId), 900);
          return;
        }
        setBusy(false);
        if (next.status === "succeeded") onDone();
        if (next.status === "failed") setError(jobErrorText(next));
      } catch (err) {
        // A single flaky poll must not abandon a server-side job that is still
        // running. Retry with backoff, then surface the error.
        failuresRef.current += 1;
        if (failuresRef.current <= 4) {
          setError("连接短暂中断，正在重试…");
          timerRef.current = window.setTimeout(() => void poll(jobId), 1200 * failuresRef.current);
          return;
        }
        setBusy(false);
        setError(errorText(err));
      }
    },
    [onDone],
  );

  const submit = useCallback(async () => {
    const value = source.trim();
    if (!value) {
      setError("先贴一个视频链接，或填写本地视频路径。");
      return;
    }
    setError("");
    failuresRef.current = 0;
    setBusy(true);
    try {
      const created = await createIngestion({ source: value, mode, scenario });
      setJob(created);
      if (ACTIVE_STATUSES.has(created.status)) {
        timerRef.current = window.setTimeout(() => void poll(created.id), 600);
      } else {
        setBusy(false);
        if (created.status === "succeeded") onDone();
      }
    } catch (err) {
      setBusy(false);
      setError(errorText(err));
    }
  }, [mode, onDone, poll, scenario, source]);

  const reset = useCallback(() => {
    stopPolling();
    setSource("");
    setJob(null);
    setError("");
    setBusy(false);
    onClose();
  }, [onClose, stopPolling]);

  return { source, setSource, mode, setMode, scenario, setScenario, job, error, busy, submit, reset };
}