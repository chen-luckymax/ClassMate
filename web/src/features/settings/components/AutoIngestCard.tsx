import { useEffect, useState } from "react";
import type { Preferences } from "../../../shared/api/client";
import type { SaveErrorMap, SavedMap, SavingMap } from "../hooks/useSettingsData";
import { SaveErrorNote } from "./SaveErrorNote";

interface AutoIngestCardProps {
  prefs: Preferences;
  saving: SavingMap;
  errors: SaveErrorMap;
  saved: SavedMap;
  onChange: (patch: Partial<Preferences>, key: string) => Promise<boolean>;
}

const POLICIES = [
  { value: "whitelist_auto", label: "白名单自动", hint: "B 站 / YouTube 等学习站点自动接上" },
  { value: "ask", label: "总是询问", hint: "每次打开视频都先问一句" },
  { value: "off", label: "关闭", hint: "不主动识别，需要时手动导入" },
] as const;

const CARD_KEYS = ["auto_ingest_policy", "auto_ingest_whitelist"];

export function AutoIngestCard({ prefs, saving, errors, saved, onChange }: AutoIngestCardProps) {
  const [whitelist, setWhitelist] = useState((prefs.auto_ingest_whitelist ?? []).join(", "));
  const [lastAttempt, setLastAttempt] = useState<{ patch: Partial<Preferences>; key: string } | null>(null);

  useEffect(() => {
    setWhitelist((prefs.auto_ingest_whitelist ?? []).join(", "));
  }, [prefs.auto_ingest_whitelist]);

  const busy = CARD_KEYS.some((key) => saving[key]);
  const cardError = CARD_KEYS.map((key) => errors[key]).find((error) => error) ?? null;
  const anySaved = CARD_KEYS.some((key) => saved[key]);

  const applyChange = async (patch: Partial<Preferences>, key: string) => {
    setLastAttempt({ patch, key });
    await onChange(patch, key);
  };

  const retry = () => {
    if (lastAttempt) void applyChange(lastAttempt.patch, lastAttempt.key);
  };

  const saveWhitelist = () => {
    const items = whitelist
      .split(/[\s,，]+/)
      .map((item) => item.trim().toLowerCase())
      .filter(Boolean);
    void applyChange({ auto_ingest_whitelist: Array.from(new Set(items)) }, "auto_ingest_whitelist");
  };

  return (
    <section className="settings-card" aria-label="自动接入与隐私">
      <div className="settings-card-head">
        <h2>自动接入与隐私</h2>
        <span className="muted">
          {busy ? "正在同步…" : anySaved ? "已保存" : "默认只接白名单里的学习站点"}
        </span>
      </div>
      <div className="policy-list" role="group" aria-label="自动接入策略">
        {POLICIES.map((policy) => (
          <button
            key={policy.value}
            type="button"
            className={`policy-option${prefs.auto_ingest_policy === policy.value ? " active" : ""}`}
            aria-pressed={prefs.auto_ingest_policy === policy.value}
            disabled={busy}
            onClick={() => void applyChange({ auto_ingest_policy: policy.value }, "auto_ingest_policy")}
          >
            <b>{policy.label}</b>
            <small>{policy.hint}</small>
          </button>
        ))}
      </div>
      <label className="whitelist-field">
        <span>自动接入白名单</span>
        <div className="whitelist-row">
          <input
            value={whitelist}
            onChange={(event) => setWhitelist(event.target.value)}
            placeholder="bilibili.com, youtube.com"
            aria-label="自动接入白名单"
          />
          <button type="button" className="btn btn-ghost" disabled={busy} onClick={saveWhitelist}>
            保存白名单
          </button>
        </div>
        <small>用逗号分隔域名；不截图、不读取页面内容，只做地址识别。</small>
      </label>
      <SaveErrorNote error={cardError} onRetry={retry} />
    </section>
  );
}
