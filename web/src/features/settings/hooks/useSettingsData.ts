import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  fetchExplanationPrefs,
  fetchHealth,
  fetchLearnerMe,
  fetchPreferences,
  patchExplanationPrefs,
  patchPreferences,
  type ExplanationPreferences,
  type ExplanationPreferencesPatch,
  type Health,
  type LearnerMe,
  type Preferences,
} from "../../../shared/api/client";

export interface SettingsError {
  message: string;
  detail: string;
}

/** 按保存项 key 记录是否正在保存。 */
export type SavingMap = Record<string, boolean>;
/** 按保存项 key 记录最近一次保存失败的错误。 */
export type SaveErrorMap = Record<string, SettingsError>;
/** 按保存项 key 记录最近一次保存是否成功（用于“已保存”反馈）。 */
export type SavedMap = Record<string, boolean>;

function toSettingsError(err: unknown): SettingsError {
  const detail =
    err instanceof ApiError
      ? [err.code, err.requestId ? `请求号 ${err.requestId}` : "", `HTTP ${err.status}`]
          .filter(Boolean)
          .join(" · ")
      : err instanceof Error
        ? err.message
        : "";
  return {
    message: err instanceof Error ? err.message : "保存设置失败，请稍后再试。",
    detail,
  };
}

export function useSettingsData() {
  const [prefs, setPrefs] = useState<Preferences | null>(null);
  const [learner, setLearner] = useState<LearnerMe | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [explainPrefs, setExplainPrefs] = useState<ExplanationPreferences | null>(null);
  const [loading, setLoading] = useState(true);
  // 首次加载失败（读取链路），与单项保存失败分开。
  const [loadError, setLoadError] = useState<SettingsError | null>(null);
  const [savingMap, setSavingMap] = useState<SavingMap>({});
  const [errorMap, setErrorMap] = useState<SaveErrorMap>({});
  const [savedMap, setSavedMap] = useState<SavedMap>({});

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    const [prefsRes, learnerRes, healthRes, explainRes] = await Promise.allSettled([
      fetchPreferences(),
      fetchLearnerMe(),
      fetchHealth(),
      fetchExplanationPrefs(),
    ]);
    setPrefs(prefsRes.status === "fulfilled" ? prefsRes.value : null);
    setLearner(learnerRes.status === "fulfilled" ? learnerRes.value : null);
    setHealth(healthRes.status === "fulfilled" ? healthRes.value : null);
    setExplainPrefs(explainRes.status === "fulfilled" ? explainRes.value : null);
    if (prefsRes.status === "rejected") {
      setLoadError(toSettingsError(prefsRes.reason));
    } else if (explainRes.status === "rejected") {
      setLoadError(toSettingsError(explainRes.reason));
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const beginSave = useCallback((key: string) => {
    setSavingMap((prev) => ({ ...prev, [key]: true }));
    setErrorMap((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setSavedMap((prev) => ({ ...prev, [key]: false }));
  }, []);

  const finishSave = useCallback((key: string) => {
    setSavingMap((prev) => ({ ...prev, [key]: false }));
  }, []);

  const failSave = useCallback((key: string, err: unknown) => {
    setErrorMap((prev) => ({ ...prev, [key]: toSettingsError(err) }));
  }, []);

  const updatePrefs = useCallback(
    async (patch: Partial<Preferences>, key: string): Promise<boolean> => {
      if (savingMap[key]) return false;
      beginSave(key);
      try {
        const next = await patchPreferences(patch);
        setPrefs(next);
        setSavedMap((prev) => ({ ...prev, [key]: true }));
        return true;
      } catch (err) {
        failSave(key, err);
        return false;
      } finally {
        finishSave(key);
      }
    },
    [savingMap, beginSave, finishSave, failSave],
  );

  const updateExplainPrefs = useCallback(
    async (patch: ExplanationPreferencesPatch, key: string): Promise<boolean> => {
      if (savingMap[key]) return false;
      beginSave(key);
      try {
        const next = await patchExplanationPrefs(patch);
        setExplainPrefs(next);
        setSavedMap((prev) => ({ ...prev, [key]: true }));
        return true;
      } catch (err) {
        failSave(key, err);
        return false;
      } finally {
        finishSave(key);
      }
    },
    [savingMap, beginSave, finishSave, failSave],
  );

  return {
    prefs,
    learner,
    health,
    explainPrefs,
    loading,
    loadError,
    savingMap,
    errorMap,
    savedMap,
    updatePrefs,
    updateExplainPrefs,
    reload: load,
  };
}
