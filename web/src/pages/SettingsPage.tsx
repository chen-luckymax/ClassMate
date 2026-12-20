import type { Preferences } from "../shared/api/client";
import { AutoIngestCard } from "../features/settings/components/AutoIngestCard";
import { ExplanationPrefsCard } from "../features/settings/components/ExplanationPrefsCard";
import { PetCard } from "../features/settings/components/PetCard";
import { PetControlsCard } from "../features/settings/components/PetControlsCard";
import { SaveErrorNote } from "../features/settings/components/SaveErrorNote";
import { ServiceCard } from "../features/settings/components/ServiceCard";
import { useSettingsData } from "../features/settings/hooks/useSettingsData";

interface SettingsPageProps {
  onHome: () => void;
  onToast: (message: string) => void;
}

export function SettingsPage({ onHome, onToast }: SettingsPageProps) {
  const {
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
    reload,
  } = useSettingsData();

  const change = async (patch: Partial<Preferences>, key: string): Promise<boolean> => {
    const ok = await updatePrefs(patch, key);
    if (ok) onToast(key === "auto_ingest_whitelist" ? "白名单已保存" : "偏好已同步给小页");
    return ok;
  };

  const changeExplain = async (
    patch: Parameters<typeof updateExplainPrefs>[0],
    key: string,
  ): Promise<boolean> => {
    const ok = await updateExplainPrefs(patch, key);
    if (ok) onToast("讲解偏好已保存");
    return ok;
  };

  return (
    <main className="settings-main">
      <section className="settings-hero">
        <div>
          <div className="eyebrow">课伴与设置</div>
          <h1>把小页调到最合拍。</h1>
          <p>开关、接入规则和学习记忆都在这里；改动会同时落到网页和桌面小页。</p>
        </div>
        <div className="settings-hero-actions">
          <button type="button" className="btn btn-ghost" onClick={onHome}>
            回到今日
          </button>
          {loadError && (
            <button type="button" className="btn btn-ghost" onClick={() => void reload()}>
              重新加载
            </button>
          )}
        </div>
      </section>

      {loading && !prefs && (
        <section className="settings-state" aria-live="polite">
          <b>正在读取设置…</b>
          <span>把偏好、学习记忆和本地服务状态一起取回来。</span>
        </section>
      )}

      {!loading && loadError && !prefs && (
        <section className="settings-state error" role="alert">
          <b>{loadError.message}</b>
          <span>{loadError.detail || "请确认本地 API 已启动，再重试一次。"}</span>
          <button type="button" className="btn btn-ghost" onClick={() => void reload()}>
            重新加载
          </button>
        </section>
      )}

      {prefs && (
        <div className="settings-grid">
          <PetCard prefs={prefs} learner={learner} />
          <div className="settings-stack">
            <PetControlsCard
              prefs={prefs}
              saving={savingMap}
              errors={errorMap}
              saved={savedMap}
              onChange={change}
            />
            <ExplanationPrefsCard
              explainPrefs={explainPrefs}
              saving={savingMap}
              errors={errorMap}
              saved={savedMap}
              onChange={changeExplain}
            />
            {!explainPrefs && loadError && (
              <section className="settings-card" aria-label="讲解偏好">
                <div className="settings-card-head">
                  <h2>小页怎么讲</h2>
                  <span className="muted">讲解偏好没取回来，其它设置不受影响</span>
                </div>
                <SaveErrorNote error={loadError} onRetry={() => void reload()} />
              </section>
            )}
            <AutoIngestCard
              prefs={prefs}
              saving={savingMap}
              errors={errorMap}
              saved={savedMap}
              onChange={change}
            />
          </div>
          <ServiceCard health={health} />
        </div>
      )}
    </main>
  );
}
