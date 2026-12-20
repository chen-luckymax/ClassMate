import type { Course, PlanItem, Today } from "../shared/api/client";
import { dateParts, salutation } from "../shared/lib/format";
import { ContinueCard } from "../features/today/components/ContinueCard";
import { CourseShelf } from "../features/today/components/CourseShelf";
import { DeskCard } from "../features/today/components/DeskCard";
import { TodaySkeleton } from "./TodaySkeleton";

interface TodayPageProps {
  today: Today | null;
  loading: boolean;
  error: { message: string; detail: string } | null;
  courses: Course[];
  selectedCourseId: string | null;
  selectedCourse: Course | null;
  onRetry: () => void;
  onRefresh: () => void;
  onContinue: (item: { runId: string; title: string; course: string }) => void;
  onImport: () => void;
  onSelectCourse: (course: Course) => void;
  onOpenCourse: (course: Course) => void;
  onPlanClick: (item: PlanItem) => void;
}

export function TodayPage({
  today,
  loading,
  error,
  courses,
  selectedCourseId,
  selectedCourse,
  onRetry,
  onRefresh,
  onContinue,
  onImport,
  onSelectCourse,
  onOpenCourse,
  onPlanClick,
}: TodayPageProps) {
  const now = new Date();
  const date = dateParts(now);
  const name = (today?.greeting.name ?? "").trim();
  const isEmpty = !today?.continue && courses.length === 0;

  return (
    <main className="shell today-main">
      {loading && !today ? (
        <TodaySkeleton />
      ) : error && !today ? (
        <section className="error-panel" role="alert">
          <div className="eyebrow">今日学习台</div>
          <h2>没能把今天的案头摆出来</h2>
          <p>{error.message}</p>
          <div className="error-detail">{error.detail || "请确认新 API 已启动：python -m classmate.api_fast --port 8788"}</div>
          <button className="btn btn-primary" type="button" onClick={onRetry}>
            再试一次
          </button>
        </section>
      ) : today ? (
        <>
          {error ? (
            <div className="error-banner" role="alert">
              <span>
                刷新失败：{error.message}
                {error.detail ? `（${error.detail}）` : ""}
              </span>
              <button className="btn" type="button" onClick={onRefresh}>
                重试
              </button>
            </div>
          ) : null}
          <section className="today-hero">
            <div>
              <div className="eyebrow">
                {date.month} 月 {date.day} 日 · {date.weekday} · 你的学习案头
              </div>
              <h1>
                {name ? `${salutation(now.getHours())}，${name}` : "你好呀，今天把这一节学明白。"}
                {name ? (
                  <>
                    <br />
                    今天把这一节学明白。
                  </>
                ) : null}
              </h1>
              <p>{today.greeting.subtitle}</p>
            </div>
            <div className="hero-date" aria-hidden="true">
              <div className="day">
                {String(date.month).padStart(2, "0")} / {String(date.day).padStart(2, "0")}
              </div>
              <div className="week mono">
                {date.monthEn} · {date.weekdayEn}
              </div>
            </div>
          </section>

          <div className="today-grid">
            <section aria-label="今日学习">
              <ContinueCard
                todayContinue={today.continue}
                selectedCourse={selectedCourse}
                onContinue={onContinue}
                onImport={onImport}
              />
              <CourseShelf
                courses={courses}
                selectedId={selectedCourseId}
                onSelect={(course) => onSelectCourse(course)}
                onOpen={(course) => onOpenCourse(course)}
                onImport={onImport}
              />
            </section>

            <DeskCard
              petMessage={today.pet.message}
              stats={today.stats ?? { focus_minutes_today: 0, week_minutes: 0, streak_days: 0, due_review_count: 0 }}
              plan={today.plan ?? []}
              onPlanClick={onPlanClick}
              onImport={onImport}
              empty={isEmpty}
            />
          </div>
        </>
      ) : null}
    </main>
  );
}
