import type { Course, Today } from "../shared/api/client";
import type { PaletteAction } from "./usePalette";

interface BuildPaletteActionsOptions {
  courses: Course[];
  today: Today | null;
  selectedCourse: Course | null;
  onContinue: (item: { runId: string; title: string; course: string }) => void;
  onOpenCourse: (course: Course) => void;
  refreshToday: () => void;
  onImport: () => void;
  onReview: () => void;
  onSettings: () => void;
}

export function buildPaletteActions({
  courses,
  today,
  selectedCourse,
  onContinue,
  onOpenCourse,
  refreshToday,
  onImport,
  onReview,
  onSettings,
}: BuildPaletteActionsOptions): PaletteAction[] {
  const actions: PaletteAction[] = [];
  const active = selectedCourse?.episodes?.[0] ?? today?.continue;
  if (active) {
    actions.push({
      id: "continue",
      label: `继续学习 · ${active.title}`,
      hint: "Classroom",
      onRun: () =>
        onContinue({
          runId: active.run_id,
          title: active.title,
          course: selectedCourse?.title ?? today?.continue?.course ?? "",
        }),
    });
  }
  for (const course of courses) {
    actions.push({
      id: `course-${course.id}`,
      label: `进入课程 · ${course.title}`,
      hint: `${course.episode_count} 节`,
      onRun: () => onOpenCourse(course),
    });
  }
  actions.push(
    { id: "import", label: "导入新视频", hint: "链接 / 本地路径", onRun: onImport },
    { id: "review", label: "打开复盘空间", hint: "错题 / 小测", onRun: onReview },
    { id: "settings", label: "课伴与设置", hint: "小页 / 偏好", onRun: onSettings },
    { id: "refresh", label: "刷新今日数据", hint: "重新读取", onRun: refreshToday },
  );
  return actions;
}