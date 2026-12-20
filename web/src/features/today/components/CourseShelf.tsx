import { useMemo, useState } from "react";
import { Plus, Search } from "lucide-react";
import {
  episodeLeafTitle,
  isCourseActive,
  isCourseCompleted,
  type ShelfCourse,
} from "../lib/shelfTitles";
import { useShelfState } from "../hooks/useShelfState";
import { ShelfCourseCard } from "./ShelfCourseCard";

type FilterTab = "all" | "active" | "completed" | "archived";

const TABS: { key: FilterTab; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "active", label: "进行中" },
  { key: "completed", label: "已完成" },
  { key: "archived", label: "已归档" },
];

const PAGE_SIZE = 6;

interface CourseShelfProps {
  courses: ShelfCourse[];
  selectedId: string | null;
  onSelect: (course: ShelfCourse) => void;
  onOpen: (course: ShelfCourse) => void;
  onImport: () => void;
}

function matchesQuery(course: ShelfCourse, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  if (course.title.toLowerCase().includes(q)) return true;
  return (course.episodes ?? []).some((episode) =>
    episodeLeafTitle(episode, course.title).toLowerCase().includes(q),
  );
}

export function CourseShelf({ courses, selectedId, onSelect, onOpen, onImport }: CourseShelfProps) {
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState<FilterTab>("all");
  const [expanded, setExpanded] = useState(false);
  const { pinned, archived, togglePin, toggleArchive } = useShelfState();

  const visible = useMemo(() => {
    const pinnedSet = new Set(pinned);
    const archivedSet = new Set(archived);
    const filtered = courses.filter((course) => {
      const isArchived = archivedSet.has(course.id);
      if (tab === "archived") return isArchived && matchesQuery(course, query);
      if (isArchived) return false;
      if (tab === "active") return isCourseActive(course) && matchesQuery(course, query);
      if (tab === "completed") return isCourseCompleted(course) && matchesQuery(course, query);
      return matchesQuery(course, query);
    });
    return [...filtered].sort((a, b) => Number(pinnedSet.has(b.id)) - Number(pinnedSet.has(a.id)));
  }, [courses, pinned, archived, tab, query]);

  const shown = expanded ? visible : visible.slice(0, PAGE_SIZE);

  return (
    <section className="shelf" aria-label="课程书架">
      <div className="shelf-head">
        <div>
          <h2>课程书架</h2>
          <span>{`共 ${courses.length} 门课`}</span>
        </div>
        <button type="button" className="btn" onClick={onImport}>
          <Plus size={14} aria-hidden="true" />
          添加课程
        </button>
      </div>

      <div className="shelf-toolbar">
        <label className="shelf-search">
          <Search size={14} aria-hidden="true" />
          <input
            type="search"
            value={query}
            placeholder="搜索课程或节标题"
            aria-label="搜索课程"
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <div className="shelf-tabs" role="tablist" aria-label="课程筛选">
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={tab === item.key}
              className={tab === item.key ? "active" : ""}
              onClick={() => setTab(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {courses.length === 0 ? (
        <button type="button" className="shelf-empty-card" onClick={onImport}>
          <Plus size={18} aria-hidden="true" />
          <b>添加第一门课</b>
          <span>导入视频链接或本地视频，小页陪你整理笔记、划出重点，再一起做题。</span>
        </button>
      ) : shown.length === 0 ? (
        <p className="shelf-empty-hint">没有匹配的课程，换个关键词或切换筛选。</p>
      ) : (
        <>
          <div className="shelf-grid">
            {shown.map((course, index) => (
              <ShelfCourseCard
                key={course.id}
                course={course}
                index={index}
                selected={course.id === selectedId}
                pinned={pinned.includes(course.id)}
                archived={archived.includes(course.id)}
                onSelect={() => onSelect(course)}
                onOpen={() => onOpen(course)}
                onTogglePin={() => togglePin(course.id)}
                onToggleArchive={() => toggleArchive(course.id)}
              />
            ))}
          </div>
          {visible.length > PAGE_SIZE && (
            <button type="button" className="shelf-expand" onClick={() => setExpanded((value) => !value)}>
              {expanded ? "收起" : `展开全部 ${visible.length} 门`}
            </button>
          )}
        </>
      )}
    </section>
  );
}
