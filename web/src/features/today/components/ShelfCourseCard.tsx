import { Pin, Archive, LogIn } from "lucide-react";
import {
  coursePercent,
  episodeLeafTitle,
  latestEpisode,
  type ShelfCourse,
} from "../lib/shelfTitles";

const COVER_TONES = ["cover-ink", "cover-clay", "cover-ochre", "cover-blue"];

interface ShelfCourseCardProps {
  course: ShelfCourse;
  index: number;
  selected: boolean;
  pinned: boolean;
  archived: boolean;
  onSelect: () => void;
  onOpen: () => void;
  onTogglePin: () => void;
  onToggleArchive: () => void;
}

export function ShelfCourseCard({
  course,
  index,
  selected,
  pinned,
  archived,
  onSelect,
  onOpen,
  onTogglePin,
  onToggleArchive,
}: ShelfCourseCardProps) {
  const latest = latestEpisode(course);
  const leaf = episodeLeafTitle(latest, course.title);
  const percent = coursePercent(course);
  const tone = COVER_TONES[index % COVER_TONES.length];

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onSelect();
    }
  };

  return (
    <div
      className={`course-card${selected ? " selected" : ""}${archived ? " archived" : ""}`}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onClick={onSelect}
      onKeyDown={handleKeyDown}
    >
      <div className={`course-cover ${tone}`} data-no={String(index + 1).padStart(2, "0")}>
        <div>
          <div className="cover-kicker">COURSE {String(index + 1).padStart(2, "0")}</div>
          <div className="cover-title">{course.title}</div>
        </div>
        <div className="cover-meta">
          <span>{leaf || "等待第一节"}</span>
          <span className="mono">{percent}%</span>
        </div>
      </div>

      <div className="course-info">
        <span>
          {course.completed_count > 0 ? `已完成 ${course.completed_count} 节` : "刚刚开始"}
          {latest?.updated_at ? ` · ${latest.updated_at.slice(5, 10)}` : ""}
        </span>
        <b>
          {course.completed_count} / {course.episode_count}
        </b>
      </div>

      <div className="course-actions">
        <button
          type="button"
          className="shelf-action"
          onClick={(event) => {
            event.stopPropagation();
            onTogglePin();
          }}
        >
          <Pin size={13} aria-hidden="true" />
          {pinned ? "取消置顶" : "置顶"}
        </button>
        <button
          type="button"
          className="shelf-action"
          onClick={(event) => {
            event.stopPropagation();
            onToggleArchive();
          }}
        >
          <Archive size={13} aria-hidden="true" />
          {archived ? "取消归档" : "归档"}
        </button>
        <button
          type="button"
          className="btn btn-primary shelf-open"
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
        >
          <LogIn size={13} aria-hidden="true" />
          进入课堂
        </button>
      </div>
    </div>
  );
}
