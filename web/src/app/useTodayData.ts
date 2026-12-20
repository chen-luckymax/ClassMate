import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, fetchToday, type Today } from "../shared/api/client";

export interface TodayError {
  message: string;
  detail: string;
}

export function useTodayData() {
  const [today, setToday] = useState<Today | null>(null);
  const [error, setError] = useState<TodayError | null>(null);
  const [loading, setLoading] = useState(true);
  const abortRef = useRef<AbortController | null>(null);

  const loadToday = useCallback(async (): Promise<boolean> => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setLoading(true);
    setError(null);
    try {
      const payload = await fetchToday(controller.signal);
      setToday(payload);
      setLoading(false);
      return true;
    } catch (err) {
      if (controller.signal.aborted) return false;
      const detail =
        err instanceof ApiError
          ? [err.code, err.requestId ? `请求号 ${err.requestId}` : "", `HTTP ${err.status}`]
              .filter(Boolean)
              .join(" · ")
          : err instanceof Error
            ? err.message
            : "未知错误";
      setError({ message: err instanceof Error ? err.message : "加载失败，请稍后再试。", detail });
      setLoading(false);
      return false;
    }
  }, []);

  useEffect(() => {
    void loadToday();
    return () => abortRef.current?.abort();
  }, [loadToday]);

  return { today, error, loading, loadToday };
}