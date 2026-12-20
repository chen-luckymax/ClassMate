import { useState } from "react";
import type {
  ExplanationPreferences,
  ExplanationPreferencesPatch,
} from "../../../shared/api/client";
import type { SaveErrorMap, SavedMap, SavingMap } from "../hooks/useSettingsData";
import { SaveErrorNote } from "./SaveErrorNote";

interface ExplanationPrefsCardProps {
  explainPrefs: ExplanationPreferences | null;
  saving: SavingMap;
  errors: SaveErrorMap;
  saved: SavedMap;
  onChange: (patch: ExplanationPreferencesPatch, key: string) => Promise<boolean>;
}

const STYLE_OPTIONS = [
  { value: "conclusion_first", label: "先给结论", hint: "开门见山点出答案，再展开" },
  { value: "derivation_first", label: "先看推导", hint: "一步步推到结论，再收束" },
] as const;

const ANALOGY_OPTIONS = [
  { value: true, label: "常用", hint: "多用生活化比喻帮着理解" },
  { value: false, label: "不用", hint: "直接讲概念，少打比方" },
] as const;

const LENGTH_OPTIONS = [
  { value: "brief", label: "简短", hint: "几句话说清卡点" },
  { value: "normal", label: "适中", hint: "结论加上必要展开" },
  { value: "detailed", label: "详细", hint: "多给例子和推导过程" },
] as const;

const CARD_KEYS = ["explanation.style", "explanation.analogy", "explanation.length"];

export function ExplanationPrefsCard({
  explainPrefs,
  saving,
  errors,
  saved,
  onChange,
}: ExplanationPrefsCardProps) {
  const [lastAttempt, setLastAttempt] = useState<{
    patch: ExplanationPreferencesPatch;
    key: string;
  } | null>(null);

  const busy = CARD_KEYS.some((key) => saving[key]);
  const cardError = CARD_KEYS.map((key) => errors[key]).find((error) => error) ?? null;
  const anySaved = CARD_KEYS.some((key) => saved[key]);

  const applyChange = async (patch: ExplanationPreferencesPatch, key: string) => {
    setLastAttempt({ patch, key });
    await onChange(patch, key);
  };

  const retry = () => {
    if (lastAttempt) void applyChange(lastAttempt.patch, lastAttempt.key);
  };

  if (!explainPrefs) return null;
  const { style, analogy, length } = explainPrefs.effective;

  return (
    <section className="settings-card" aria-label="讲解偏好">
      <div className="settings-card-head">
        <h2>小页怎么讲</h2>
        <span className="muted">
          {busy ? "正在同步…" : anySaved ? "已保存" : "偏好会带到之后的每一次讲解里"}
        </span>
      </div>

      <div className="explain-row">
        <div>
          <b>讲解顺序</b>
          <small>结论先出，还是推导先行</small>
        </div>
        <div className="explain-pill-group" role="group" aria-label="讲解顺序">
          {STYLE_OPTIONS.map((option) => (
            <button
              type="button"
              key={option.value}
              className={`explain-pill${style === option.value ? " active" : ""}`}
              aria-pressed={style === option.value}
              disabled={busy}
              onClick={() => void applyChange({ style: option.value }, "explanation.style")}
            >
              {option.label}
              <small>{option.hint}</small>
            </button>
          ))}
        </div>
      </div>

      <div className="explain-row">
        <div>
          <b>生活比喻</b>
          <small>讲解时要不要打比方</small>
        </div>
        <div className="explain-pill-group" role="group" aria-label="生活比喻">
          {ANALOGY_OPTIONS.map((option) => (
            <button
              type="button"
              key={String(option.value)}
              className={`explain-pill${analogy === option.value ? " active" : ""}`}
              aria-pressed={analogy === option.value}
              disabled={busy}
              onClick={() => void applyChange({ analogy: option.value }, "explanation.analogy")}
            >
              {option.label}
              <small>{option.hint}</small>
            </button>
          ))}
        </div>
      </div>

      <div className="explain-row">
        <div>
          <b>默认篇幅</b>
          <small>一次讲解讲多长</small>
        </div>
        <div className="explain-pill-group" role="group" aria-label="默认篇幅">
          {LENGTH_OPTIONS.map((option) => (
            <button
              type="button"
              key={option.value}
              className={`explain-pill${length === option.value ? " active" : ""}`}
              aria-pressed={length === option.value}
              disabled={busy}
              onClick={() => void applyChange({ length: option.value }, "explanation.length")}
            >
              {option.label}
              <small>{option.hint}</small>
            </button>
          ))}
        </div>
      </div>
      <SaveErrorNote error={cardError} onRetry={retry} />
    </section>
  );
}
