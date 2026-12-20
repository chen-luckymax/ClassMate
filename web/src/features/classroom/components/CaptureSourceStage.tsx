import { useRef } from "react";

interface CaptureSourceStageProps {
  disabled: boolean;
  busy: boolean;
  error: string;
  onPickDisplay: () => void;
  onPickFile: (file: File) => void;
}

/** First step: share a screen/tab/window, or fall back to an uploaded image. */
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
          截取屏幕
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
        <p className="capture-hint">浏览器会弹出分享选择，选正在看的视频或整页即可。</p>
      )}
    </div>
  );
}
