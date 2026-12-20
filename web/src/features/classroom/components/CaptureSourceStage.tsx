import { useRef } from "react";

interface CaptureSourceStageProps {
  disabled: boolean;
  busy: boolean;
  error: string;
  onPickDisplay: () => void;
  onPickFile: (file: File) => void;
}

/** First step: grab the full screen on the local machine, or upload an image. */
export function CaptureSourceStage({ disabled, busy, error, onPickDisplay, onPickFile }: CaptureSourceStageProps) {
  const fileInput = useRef<HTMLInputElement | null>(null);

  const handleChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) onPickFile(file);
  };

  return (
    <div className="capture-stage">
      <div className="capture-source">
        <button type="button" className="quick-btn capture-primary" onClick={onPickDisplay} disabled={disabled || busy}>
          截取当前屏幕
        </button>
        <button type="button" className="quick-btn" onClick={() => fileInput.current?.click()} disabled={disabled || busy}>
          上传截图
        </button>
        <input ref={fileInput} type="file" accept="image/png,image/jpeg,image/webp" hidden onChange={handleChange} />
      </div>
      {error ? (
        <p className="capture-error" role="alert">
          {error}
        </p>
      ) : (
        <p className="capture-hint">本机直接截取当前屏幕，不会弹出共享屏幕选择；截不到时可以上传截图。</p>
      )}
    </div>
  );
}
