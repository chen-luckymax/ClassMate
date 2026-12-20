import { useCallback, useEffect, useState } from "react";
import {
  fetchReviewOverview,
  postReviewAttempt,
  postReviewFlag,
  postReviewMastered,
  type ReviewAttemptOut,
} from "../../../shared/api/client";
import type { ReviewFlagPayload, ReviewOverviewLocal } from "../reviewTypes";
import { toReviewError, type ReviewError } from "../reviewFormat";

type BankItem = ReviewOverviewLocal["mastered"][number];

export function useReviewData() {
  const [overview, setOverview] = useState<ReviewOverviewLocal | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState<ReviewError | null>(null);

  const load = useCallback(async (initial = false) => {
    if (initial) setLoading(true);
    try {
      const next = await fetchReviewOverview();
      setOverview(next as unknown as ReviewOverviewLocal);
      setError(null);
    } catch (err) {
      setError(toReviewError(err));
    } finally {
      if (initial) setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(true);
  }, [load]);

  const attempt = useCallback(
    async (itemKey: string, result: "remembered" | "forgot"): Promise<ReviewAttemptOut | null> => {
      if (busy) return null;
      setBusy(itemKey);
      setError(null);
      try {
        const out = await postReviewAttempt(itemKey, result);
        await load(false);
        return out;
      } catch (err) {
        setError(toReviewError(err));
        return null;
      } finally {
        setBusy("");
      }
    },
    [busy, load],
  );

  const mastered = useCallback(
    async (itemKey: string, value = true): Promise<BankItem | null> => {
      if (busy) return null;
      setBusy(itemKey);
      setError(null);
      try {
        const item = await postReviewMastered(itemKey, value);
        await load(false);
        return item as unknown as BankItem;
      } catch (err) {
        setError(toReviewError(err));
        return null;
      } finally {
        setBusy("");
      }
    },
    [busy, load],
  );

  const flag = useCallback(
    async (itemKey: string, patch: ReviewFlagPayload): Promise<boolean> => {
      if (busy) return false;
      setBusy(itemKey);
      setError(null);
      try {
        await postReviewFlag(itemKey, patch);
        await load(false);
        return true;
      } catch (err) {
        setError(toReviewError(err));
        return false;
      } finally {
        setBusy("");
      }
    },
    [busy, load],
  );

  return {
    overview,
    loading,
    busy,
    error,
    attempt,
    mastered,
    flag,
    reload: () => load(true),
    clearError: () => setError(null),
  };
}
