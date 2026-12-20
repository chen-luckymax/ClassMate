import { useState } from "react";

interface FocusEditBarProps {
  initialText: string;
  disabled: boolean;
  onSave: (text: string) => void;
  onCancel: () => void;
}

/** Compact inline editor for the current focus text; keeps the existing source. */
export function FocusEditBar({ initialText, disabled, onSave, onCancel }: FocusEditBarProps) {
  const [value, setValue] = useState(initialText);
  const trimmed = value.trim();

  return (
    <div className="focus-edit-bar" role="group" aria-label="修改所指内容">
      <textarea
        value={value}
        rows={2}
        maxLength={800}
        aria-label="所指内容文本"
        onChange={(event) => setValue(event.target.value)}
      />
      <div className="focus-edit-actions">
        <button type="button" className="quick-btn" onClick={onCancel} disabled={disabled}>
          取消
        </button>
        <button
          type="button"
          className="quick-btn capture-primary"
          onClick={() => onSave(trimmed)}
          disabled={disabled || !trimmed}
        >
          保存
        </button>
      </div>
    </div>
  );
}
