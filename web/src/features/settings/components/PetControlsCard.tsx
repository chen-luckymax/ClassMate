import { useState } from "react";
import type { Preferences } from "../../../shared/api/client";
import type { SaveErrorMap, SavedMap, SavingMap } from "../hooks/useSettingsData";
import { SaveErrorNote } from "./SaveErrorNote";

interface PetControlsCardProps {
  prefs: Preferences;
  saving: SavingMap;
  errors: SaveErrorMap;
  saved: SavedMap;
  onChange: (patch: Partial<Preferences>, key: string) => Promise<boolean>;
}

const TOGGLES: { key: keyof Preferences; label: string; hint: string }[] = [
  { key: "dnd", label: "勿扰模式", hint: "小页不主动冒泡，网页端也暂停录音转写" },
  { key: "sound", label: "短音效", hint: "点击、应答、提醒的轻提示音" },
  { key: "reduced_motion", label: "减少动态", hint: "固定姿态，保留状态和按钮反馈" },
  { key: "bubble", label: "说话气泡", hint: "动作和回应时冒一句台词" },
  { key: "pinned", label: "置顶显示", hint: "小页始终留在其他窗口上方" },
];

const SIZES = [
  { px: 96, label: "迷你" },
  { px: 112, label: "小" },
  { px: 136, label: "标准" },
  { px: 168, label: "大" },
];

const CARD_KEYS = [...TOGGLES.map((item) => String(item.key)), "size"];

export function PetControlsCard({ prefs, saving, errors, saved, onChange }: PetControlsCardProps) {
  const [lastAttempt, setLastAttempt] = useState<{ patch: Partial<Preferences>; key: string } | null>(null);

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

  return (
    <section className="settings-card" aria-label="小页开关">
      <div className="settings-card-head">
        <h2>小页怎么陪你</h2>
        <span className="muted">
          {busy ? "正在同步…" : anySaved ? "已保存" : "改动会同步到桌面小页"}
        </span>
      </div>
      <div className="pref-toggle-list">
        {TOGGLES.map((item) => {
          const value = Boolean(prefs[item.key]);
          const itemBusy = Boolean(saving[String(item.key)]);
          return (
            <div className="pref-row" key={item.key}>
              <div>
                <b>{item.label}</b>
                <small>{item.hint}</small>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={value}
                aria-label={item.label}
                className={`switch${value ? " on" : ""}`}
                disabled={busy}
                onClick={() => void applyChange({ [item.key]: !value } as Partial<Preferences>, String(item.key))}
              >
                <span>{itemBusy ? "…" : value ? "开" : "关"}</span>
              </button>
            </div>
          );
        })}
      </div>
      <div className="pref-size-row">
        <div>
          <b>小页大小</b>
          <small>拖拽或缩放到顺眼的大小</small>
        </div>
        <div className="size-pills" role="group" aria-label="小页大小">
          {SIZES.map((item) => (
            <button
              type="button"
              key={item.px}
              className={prefs.size === item.px ? "active" : undefined}
              disabled={busy}
              onClick={() => void applyChange({ size: item.px }, "size")}
            >
              {item.label}
              <small>{item.px}</small>
            </button>
          ))}
        </div>
      </div>
      <SaveErrorNote error={cardError} onRetry={retry} />
    </section>
  );
}
