import { useMemo, useState } from "react";
import type { Course } from "../shared/api/client";
import "../styles/review-p63.css";
import { BankCard } from "../features/review/components/BankCard";
import { FocusCard } from "../features/review/components/FocusCard";
import { PracticeCard } from "../features/review/components/PracticeCard";
import { QuizEntryCard } from "../features/review/components/QuizEntryCard";
import { ReviewHeader } from "../features/review/components/ReviewHeader";
import { StageRail } from "../features/review/components/StageRail";
import { WeakPointsCard } from "../features/review/components/WeakPointsCard";
import { QuizPage } from "../features/review/pages/QuizPage";
import { useReviewData } from "../features/review/hooks/useReviewData";
import { useReviewPanel } from "../features/review/hooks/useReviewPanel";
import type { BankReviewItem, FocusStatsLocal, ReviewFlagPayload } from "../features/review/reviewTypes";
import { isDue, shortDate } from "../features/review/reviewFormat";

interface ReviewPageProps {
  courses: Course[];
  onHome: () => void;
  onToast: (message: string) => void;
  onOpenSource: (runId: string) => void;
}

const EMPTY_FOCUS: FocusStatsLocal = { today_minutes: 0, week_minutes: 0, streak_days: 0, days: [] };

export function ReviewPage({ courses, onHome, onToast, onOpenSource }: ReviewPageProps) {
  const { overview, loading, busy, error, attempt, mastered, flag, reload, clearError } = useReviewData();
  const panel = useReviewPanel();
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  const pending = overview?.pending ?? [];
  const masteredItems = overview?.mastered ?? [];
  const stats = overview?.stats ?? {
    pending_count: 0,
    due_count: 0,
    scheduled_count: 0,
    mastered_count: 0,
    answered_today: 0,
    correct_today: 0,
  };
  const focus = overview?.focus ?? EMPTY_FOCUS;

  const bankItems = useMemo<BankReviewItem[]>(() => {
    const source = overview?.all_items ?? overview?.bank;
    if (source && source.length > 0) return source;
    const map = new Map<string, BankReviewItem>();
    for (const item of [...pending, ...masteredItems]) map.set(item.item_key, item);
    return [...map.values()];
  }, [overview, pending, masteredItems]);

  const activeItem =
    bankItems.find((item) => item.item_key === selectedKey) ?? bankItems.find(isDue) ?? null;

  const handleSelect = (item: BankReviewItem) => {
    setSelectedKey(item.item_key);
    document.getElementById("review-practice")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const handleAttempt = async (result: "remembered" | "forgot") => {
    if (!activeItem) return null;
    const out = await attempt(activeItem.item_key, result);
    if (out) {
      // 保留本题选中，让练习区的作答小结/「下一题」接续不被刷新冲掉。
      setSelectedKey(activeItem.item_key);
      onToast(
        result === "forgot"
          ? "还没掌握，已排到下一轮并标记为没懂；解析和原文留在卡片里。"
          : `记住了，下次复习 ${shortDate(out.next_due_at)}。`,
      );
    }
    return out;
  };

  const handleMastered = async (): Promise<boolean> => {
    if (!activeItem) return false;
    const result = await mastered(activeItem.item_key, true);
    if (!result) return false;
    setSelectedKey(null);
    onToast("已收进「已掌握」，之后也能重新加入复习。");
    return true;
  };

  const handleFlag = async (patch: ReviewFlagPayload): Promise<boolean> => {
    if (!activeItem) return false;
    return flag(activeItem.item_key, patch);
  };

  const handleReopen = async (item: BankReviewItem) => {
    const result = await mastered(item.item_key, false);
    if (result) {
      setSelectedKey(result.item_key);
      onToast("已重新加入待复习队列。");
    }
  };

  return (
    <main className="shell py-8 pb-12">
      <ReviewHeader onHome={onHome} />

      {loading && !overview ? (
        <section className="rounded-[14px] border border-line bg-surface px-5 py-8 text-[14px] text-ink-2" aria-live="polite">
          正在整理你的错题、薄弱点和专注记录…
        </section>
      ) : null}

      {!loading && error && !overview ? (
        <section className="rounded-[14px] border border-accent/30 bg-surface px-5 py-6" role="alert">
          <h2 className="font-serif text-[20px] font-bold text-ink">没能打开复盘空间</h2>
          <p className="mt-1 text-[13.5px] text-ink-2">{error.message}</p>
          <p className="mt-1 text-[12px] text-ink-3">{error.detail || "请确认本地 API 已启动，再重试一次。"}</p>
          <button type="button" className="btn btn-primary mt-3" onClick={() => void reload()}>再试一次</button>
        </section>
      ) : null}

      {panel.quizOpen ? (
        <QuizPage
          courses={courses}
          initialScope={panel.quizScope}
          onBack={panel.closeQuiz}
          onOpenSource={onOpenSource}
        />
      ) : overview ? (
        <>
          {error ? (
            <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-[10px] border border-accent/30 bg-accent-soft/60 px-4 py-2.5 text-[13px] text-accent-deep" role="alert">
              <span>{error.message}{error.detail ? `（${error.detail}）` : ""}</span>
              <span className="flex gap-2">
                <button type="button" className="font-semibold underline" onClick={() => void reload()}>重试</button>
                <button type="button" className="font-semibold underline" onClick={clearError}>知道了</button>
              </span>
            </div>
          ) : null}
          <StageRail stats={stats as never} practicing={Boolean(activeItem)} />
          <div className="mt-6 grid items-start gap-6 lg:grid-cols-[minmax(0,1.5fr)_minmax(300px,0.85fr)]">
            <div className="space-y-5">
              <div id="review-practice" className="scroll-mt-24">
                <PracticeCard
                  item={activeItem}
                  busy={busy === activeItem?.item_key}
                  onAttempt={handleAttempt}
                  onMastered={handleMastered}
                  onFlag={handleFlag}
                  onOpenSource={onOpenSource}
                />
              </div>
              <BankCard
                items={bankItems}
                activeKey={activeItem?.item_key ?? ""}
                busy={Boolean(busy)}
                initialConcept={panel.practiceConcept}
                onSelect={handleSelect}
                onReopen={(item) => void handleReopen(item)}
                onClearConceptFilter={panel.clearPracticeConcept}
              />
              <QuizEntryCard courses={courses} onStart={panel.openQuiz} />
            </div>
            <aside className="space-y-5">
              <FocusCard focus={focus} />
              <WeakPointsCard
                weak={overview.weak_concepts as never}
                issues={overview.misconceptions as never}
                onOpenSource={onOpenSource}
                onPracticeConcept={panel.practiceConceptFor}
              />
            </aside>
          </div>
        </>
      ) : null}
    </main>
  );
}
