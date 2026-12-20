import type { SettingsError } from "../hooks/useSettingsData";

interface SaveErrorNoteProps {
  error: SettingsError | null;
  onRetry: () => void;
}

/** 卡片内联保存错误提示：只在出错的卡片内展示，附“重试”。 */
export function SaveErrorNote({ error, onRetry }: SaveErrorNoteProps) {
  if (!error) return null;
  return (
    <div className="settings-inline-error" role="alert">
      <span>
        {error.message} {error.detail && <em>{error.detail}</em>}
      </span>
      <button type="button" className="btn btn-ghost" onClick={onRetry}>
        重试
      </button>
    </div>
  );
}
