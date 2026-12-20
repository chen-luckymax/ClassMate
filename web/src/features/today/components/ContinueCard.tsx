import { ArrowRight, PlayCircle, Upload } from "lucide-react";
import type { ContinueItem } from "../../../shared/api/client";
import { cleanEpisodeTitle, type ShelfCourse } from "../lib/shelfTitles";

interface ContinueCardProps {
  todayContinue: ContinueItem | null | undefined;
  selectedCourse: ShelfCourse | null;
  onContinue: (item: { runId: string; title: string; course: string }) => void;
  onImport: () => void;
}

interface ActiveRun {
  runId: string;
  title: string;
  displayTitle?: string;
  course: string;
  progress: number;
  position: number;
  duration: number;
  lastSeenAt: string;
}

function formatDuration(seconds: number): string {
  if (!seconds || seconds <= 0) return "";
  const total = Math.round(seconds);
  const minutes = Math.floor(total / 60);
  const secs = total % 60;
  return minutes > 0 ? `${minutes} 分 ${secs} 秒` : `${secs} 秒`;
}

function clampProgress(value: number | undefined): number {
  return Math.max(0, Math.min(1, value || 0));
}

function describeProgress(active: ActiveRun, selectedCourse: ShelfCourse | null): string {
  const progress = clampProgress(active.progress);
  const percent = Math.round(progress * 100);
  const duration = active.duration || 0;
  if (progress <= 0) {
    if (duration > 0) return `还没开始 · 约 ${formatDuration(duration)}`;
    if (selectedCourse) return `还没开始 · 共 ${selectedCourse.episode_count} 节`;
    return "还没开始";
  }
  if (duration > 0) {
    const remaining = Math.max(0, duration - active.position);
    if (remaining <= 0) return `已学 ${percent}% · 已学完`;
    return `已学 ${percent}% · 还剩约 ${formatDuration(remaining)}`;
  }
  return selectedCourse ? `已学 ${percent}% · 共 ${selectedCourse.episode_count} 节` : `已学 ${percent}%`;
}

export function ContinueCard({ todayContinue, selectedCourse, onContinue, onImport }: ContinueCardProps) {
  const selectedEpisode = selectedCourse?.episodes?.[0] ?? null;
  const continueRaw = todayContinue;
  const active: ActiveRun | null =
    selectedCourse && selectedEpisode
      ? {
          runId: selectedEpisode.run_id,
          title: selectedEpisode.title,
          displayTitle: selectedEpisode.display_title,
          course: selectedCourse.title,
          progress: selectedEpisode.progress,
          position: 0,
          duration: 0,
          lastSeenAt: selectedEpisode.updated_at,
        }
      : continueRaw
        ? {
            runId: continueRaw.run_id,
            title: continueRaw.title,
            displayTitle: continueRaw.display_title,
            course: continueRaw.course,
            progress: continueRaw.progress,
            position: continueRaw.position,
            duration: continueRaw.duration,
            lastSeenAt: continueRaw.last_seen_at,
          }
        : null;

  if (!active) {
    return (
      <article className="empty-card" aria-label="还没有课程">
        <span className="stamp">第一步</span>
        <h2>案头还是空的，先带一节课进来。</h2>
        <p>贴一个视频链接，或者选一个本地视频，小页会陪你整理笔记、划出重点，再一起做题。</p>
        <div className="card-actions">
          <button className="btn btn-primary" type="button" onClick={onImport}>
            <Upload size={15} aria-hidden="true" />
            导入第一节课
          </button>
          <button className="btn" type="button" onClick={onImport}>
            <PlayCircle size={15} aria-hidden="true" />
            看一段视频
          </button>
        </div>
      </article>
    );
  }

  const progress = clampProgress(active.progress);
  const percent = Math.round(progress * 100);
  const leaf = (active.displayTitle || "").trim() || cleanEpisodeTitle(active.title, active.course);
  const courseName = active.course.trim();
  const leftText = describeProgress(active, selectedCourse);

  return (
    <article className="continue-card" aria-label="继续学习">
      <div className="continue-top">
        <span className="stamp">继续学习</span>
        <span className="meta">
          {courseName
            ? `正在看 · ${courseName}`
            : active.lastSeenAt
              ? `上次听到 ${active.lastSeenAt.slice(5, 16).replace("T", " ")}`
              : "刚准备好"}
        </span>
      </div>
      <h2>{leaf}</h2>

      <div className="progress-row">
        <div
          className="progress-track"
          role="progressbar"
          aria-label={`课程进度 ${percent}%`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
        >
          <div className="progress-fill" style={{ width: `${percent}%` }} />
        </div>
        <span className="progress-num">{progress <= 0 ? "未开始" : `${percent}%`}</span>
      </div>

      <div className="continue-bottom">
        <div className="left">{leftText}</div>
        <button
          className="btn btn-primary"
          type="button"
          onClick={() => onContinue({ runId: active.runId, title: leaf, course: courseName })}
        >
          继续学习
          <ArrowRight size={15} aria-hidden="true" />
        </button>
      </div>
    </article>
  );
}
