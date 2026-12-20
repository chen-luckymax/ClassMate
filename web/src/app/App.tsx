import { useCallback, useEffect, useMemo, useState } from "react";
import { ClassroomView } from "../features/classroom/components/ClassroomView";
import { ImportDrawer } from "../features/import/components/ImportDrawer";
import { ReviewPage } from "../pages/ReviewPage";
import { SettingsPage } from "../pages/SettingsPage";
import { TodayPage } from "../pages/TodayPage";
import type { Course, PlanItem } from "../shared/api/client";
import { CommandPalette, type PaletteAction } from "./CommandPalette";
import { buildPaletteActions } from "./paletteActions";
import { TopBar } from "./TopBar";
import { useLaunchTarget } from "./useLaunchTarget";
import { useOpenSource, type ClassroomTarget } from "./useOpenSource";
import { useToast } from "./useToast";
import { useTodayData } from "./useTodayData";
import { useStudyHeartbeat } from "../shared/hooks/useStudyTimer";

type ViewName = "today" | "classroom" | "review" | "settings";

export default function App() {
  const { today, error, loading, loadToday } = useTodayData();
  const { toast, showToast } = useToast();
  const [selectedCourseId, setSelectedCourseId] = useState<string | null>(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [view, setView] = useState<ViewName>("today");
  const [classroomTarget, setClassroomTarget] = useState<ClassroomTarget | null>(null);
  const [launchPlayhead, setLaunchPlayhead] = useState<number | null>(null);
  useStudyHeartbeat(view === "classroom" ? "classroom" : view === "review" ? "review" : "other");

  const openClassroom = useCallback((target: ClassroomTarget, playhead: number | null) => {
    setClassroomTarget(target);
    setLaunchPlayhead(playhead);
    setView("classroom");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }, []);
  useLaunchTarget(today, openClassroom);
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const courses = useMemo(() => today?.courses ?? [], [today]);
  const selectedCourse = useMemo(
    () => courses.find((course) => course.id === selectedCourseId) ?? null,
    [courses, selectedCourseId],
  );

  const handleOpenCourse = useCallback(
    (course: Course) => {
      const episode = course.episodes?.[0];
      if (!episode) {
        showToast(`《${course.title}》还没有可打开的章节。`);
        return;
      }
      const leaf = (episode.display_title || "").trim() || episode.title || course.title;
      openClassroom({ runId: episode.run_id, title: leaf, course: course.title }, null);
    },
    [openClassroom, showToast],
  );

  const refreshToday = useCallback(async () => {
    const ok = await loadToday();
    showToast(ok ? "已重新读取今日数据。" : "刷新失败，已保留当前页面。");
  }, [loadToday, showToast]);

  const handleContinue = useCallback((item: ClassroomTarget) => openClassroom(item, null), [openClassroom]);

  const handleOpenSource = useOpenSource(courses, openClassroom);

  const handleNavigate = useCallback(
    (next: ViewName) => {
      if (next === "classroom") {
        const episode = selectedCourse?.episodes?.[0];
        const active =
          classroomTarget ??
          (episode
            ? { runId: episode.run_id, title: episode.title, course: selectedCourse?.title ?? "" }
            : today?.continue
              ? { runId: today.continue.run_id, title: today.continue.title, course: today.continue.course }
              : null);
        if (!active) {
          showToast("还没有可打开的课程，先带一节课进来。");
          setView("classroom");
          return;
        }
        openClassroom(active, launchPlayhead);
        return;
      }
      setView(next);
      window.scrollTo({ top: 0, behavior: "smooth" });
    },
    [classroomTarget, launchPlayhead, openClassroom, selectedCourse, showToast, today],
  );

  const openImport = useCallback(() => setImportOpen(true), []);

  const handlePlanClick = useCallback(
    (item: PlanItem) => {
      if (item.href.startsWith("/classroom")) handleNavigate("classroom");
      else if (item.href === "/review") handleNavigate("review");
      else openImport();
    },
    [handleNavigate, openImport],
  );

  const paletteActions = useMemo<PaletteAction[]>(
    () =>
      buildPaletteActions({
        courses,
        today,
        selectedCourse,
        onContinue: handleContinue,
        onOpenCourse: handleOpenCourse,
        refreshToday: () => void refreshToday(),
        onImport: openImport,
        onReview: () => handleNavigate("review"),
        onSettings: () => handleNavigate("settings"),
      }),
    [courses, handleContinue, handleNavigate, handleOpenCourse, openImport, refreshToday, selectedCourse, today],
  );

  return (
    <div className="page">
      <TopBar
        view={view}
        onNavigate={handleNavigate}
        onOpenPalette={() => setPaletteOpen(true)}
        onPetClick={() => handleNavigate("settings")}
      />
      {view === "classroom" ? (
        <ClassroomView
          runId={classroomTarget?.runId ?? null}
          title={classroomTarget?.title}
          course={classroomTarget?.course}
          initialPlayhead={launchPlayhead}
          onBack={() => setView("today")}
          onToast={showToast}
        />
      ) : view === "settings" ? (
        <SettingsPage onHome={() => handleNavigate("today")} onToast={showToast} />
      ) : view === "review" ? (
        <ReviewPage
          courses={courses}
          onHome={() => handleNavigate("today")}
          onToast={showToast}
          onOpenSource={handleOpenSource}
        />
      ) : (
        <TodayPage
          today={today}
          loading={loading}
          error={error}
          courses={courses}
          selectedCourseId={selectedCourseId}
          selectedCourse={selectedCourse}
          onRetry={() => void loadToday()}
          onRefresh={() => void refreshToday()}
          onContinue={handleContinue}
          onImport={openImport}
          onSelectCourse={(course) => setSelectedCourseId(course.id)}
          onOpenCourse={handleOpenCourse}
          onPlanClick={handlePlanClick}
        />
      )}
      {importOpen && (
        <ImportDrawer onClose={() => setImportOpen(false)} onDone={() => void loadToday()} onToast={showToast} />
      )}
      <CommandPalette open={paletteOpen} actions={paletteActions} onClose={() => setPaletteOpen(false)} />
      <div className={`toast${toast ? " show" : ""}`} role="status" aria-live="polite">
        {toast ?? ""}
      </div>
    </div>
  );
}