interface CaptureResultStageProps {
  ok: boolean;
  error: string;
  draft: string;
  warnings: string[];
  busy: boolean;
  onChangeDraft: (text: string) => void;
  onRetry: () => void;
  onConfirm: () => void;
}

/** Recognition result: editable recognized text, warnings and retry/confirm. */
export function CaptureResultStage({
  ok,
  error,
  draft,
  warnings,
  busy,
  onChangeDraft,
  onRetry,
  onConfirm,
}: CaptureResultStageProps) {
  return (
    <div className="capture-stage">
      {warnings.length > 0 ? (
        <ul className="capture-warnings">
          {warnings.map((warning, index) => (
            <li key={index}>{warning}</li>
          ))}
        </ul>
      ) : null}
      {!ok ? (
        <p className="capture-error" role="alert">
          {error || "没认出画面里的文字，请框紧一点、换一张，或改用划词。"}
        </p>
      ) : (
        <label className="capture-field">
          <span>识别到的内容（可修改）</span>
          <textarea
            value={draft}
            onChange={(event) => onChangeDraft(event.target.value)}
            rows={4}
            maxLength={800}
            placeholder="画面里识别到的文字会显示在这里，确认后作为提问对象"
          />
        </label>
      )}
      <div className="capture-actions">
        <button type="button" className="quick-btn" onClick={onRetry} disabled={busy}>
          重新选图
        </button>
        {ok ? (
          <button type="button" className="quick-btn capture-primary" onClick={onConfirm} disabled={busy || !draft.trim()}>
            确认所选文字
          </button>
        ) : null}
      </div>
    </div>
  );
}
