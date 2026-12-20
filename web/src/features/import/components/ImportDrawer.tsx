import { useEffect } from "react";
import { useIngestionJob } from "../hooks/useIngestionJob";

interface ImportDrawerProps {
  onClose: () => void;
  onDone: () => void;
  onToast: (message: string) => void;
}

const STAGE_LABELS: Record<string, string> = {
  queued: "排队中",
  pending: "准备中",
  running: "处理中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

export function ImportDrawer({ onClose, onDone, onToast }: ImportDrawerProps) {
  const done = () => {
    onDone();
    onToast("视频已导入，正在整理课堂笔记");
    onClose();
  };
  const { source, setSource, mode, setMode, job, error, busy, submit } = useIngestionJob({
    onDone: done,
    onClose,
  });

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const stage = job?.stages?.[job.stages.length - 1];
  const active = job && (job.status === "queued" || job.status === "pending" || job.status === "running");

  return (
    <div className="import-backdrop" role="presentation" onMouseDown={onClose}>
      <aside className="import-drawer" role="dialog" aria-modal="true" aria-label="导入课程视频" onMouseDown={(e) => e.stopPropagation()}>
        <header className="import-head">
          <div>
            <div className="eyebrow">导入课程</div>
            <h2>把一节视频课交给小页</h2>
          </div>
          <button type="button" className="icon-btn" aria-label="关闭导入" onClick={onClose}>
            ×
          </button>
        </header>

        <form className="import-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <label className="import-field">
            <span>视频链接或本地路径</span>
            <input
              autoFocus
              value={source}
              disabled={busy}
              onChange={(event) => setSource(event.target.value)}
              placeholder="https://www.bilibili.com/video/... 或 D:\\videos\\lesson.mp4"
            />
          </label>
          <div className="import-modes" role="group" aria-label="导入方式">
            <button type="button" className={mode === "quick" ? "active" : ""} disabled={busy} onClick={() => setMode("quick")}>
              <b>快速整理</b>
              <small>先出时间线和重点，适合马上要问</small>
            </button>
            <button type="button" className={mode === "run" ? "active" : ""} disabled={busy} onClick={() => setMode("run")}>
              <b>完整课堂</b>
              <small>转录、笔记、习题全部走完</small>
            </button>
          </div>
          {error && <p className="import-error" role="alert">{error}</p>}
          {job && (
            <div className="import-progress" aria-live="polite">
              <div className="import-progress-top">
                <b>{STAGE_LABELS[job.status] ?? job.status}</b>
                <span className="mono">{Math.round((job.progress ?? 0) * 100)}%</span>
              </div>
              <div className="progress-track"><i style={{ width: `${Math.max(4, (job.progress ?? 0) * 100)}%` }} /></div>
              {stage && (
                <small>
                  {stage.name} · {stage.message || stage.status}
                </small>
              )}
            </div>
          )}
          <div className="import-actions">
            <button type="button" className="btn btn-ghost" onClick={onClose}>
              {busy ? "放到后台并关闭" : "取消"}
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? (active ? "正在导入…" : "提交中…") : "开始导入"}
            </button>
          </div>
        </form>
      </aside>
    </div>
  );
}