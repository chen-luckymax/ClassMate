import { useEffect, useMemo, useState } from "react";
import { ArrowLeft } from "lucide-react";
import type { Course } from "../../../shared/api/client";
import { studySourceOverride } from "../../../shared/hooks/useStudyTimer";
import { useQuizRunner } from "../hooks/useQuizRunner";
import { QuizSetupCard } from "../components/quiz/QuizSetupCard";
import { QuizPaper } from "../components/quiz/QuizPaper";
import { QuizAnswerSheet } from "../components/quiz/QuizAnswerSheet";
import { QuizSummaryCard } from "../components/quiz/QuizSummaryCard";
import { QuizReviewCard } from "../components/quiz/QuizReviewCard";
import { episodeOptionLabel } from "../reviewFormat";

interface QuizPageProps {
  courses: Course[];
  /** 入口卡预选的范围 runId；空串表示“最近有笔记的一节”。 */
  initialScope?: string;
  onBack: () => void;
  onOpenSource: (runId: string) => void;
}

/**
 * 独立小测页：组装准备卡、做题区、答题卡、汇总与错题回看；
 * 具体展示拆在 features/review/components/quiz/ 下。
 */
export function QuizPage({ courses, initialScope = "", onBack, onOpenSource }: QuizPageProps) {
  const quiz = useQuizRunner();
  const [scope, setScope] = useState(initialScope);

  const scopeOptions = useMemo(() => {
    const flat = courses.flatMap((course) =>
      (course.episodes ?? [])
        .filter((episode) => episode.has_note)
        .map((episode) => ({ value: episode.run_id, label: episodeOptionLabel(course.title, episode) })),
    );
    return flat.filter(
      (item, index) => flat.findIndex((other) => other.value === item.value) === index,
    );
  }, [courses]);

  // 小测进行中把学习心跳来源覆盖为 quiz；离开页面卸载时复位。
  useEffect(() => {
    studySourceOverride.current = quiz.phase === "running" ? "quiz" : null;
    return () => {
      studySourceOverride.current = null;
    };
  }, [quiz.phase]);

  const runId = quiz.quiz?.run_id ?? "";
  const currentRecord = quiz.current ? quiz.answers[quiz.current.key] : undefined;
  const handleNext = () => {
    if (quiz.index + 1 >= quiz.total) {
      quiz.finish();
    } else {
      quiz.goNext();
    }
  };

  return (
    <main className="shell py-8 pb-12">
      <section className="mb-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="eyebrow">知识小测</div>
          <h1 className="mt-2 font-serif text-[clamp(26px,2.8vw,34px)] font-extrabold leading-tight tracking-[-0.02em] text-ink">
            挑一节笔记，趁热打铁测一遍。
          </h1>
          <p className="mt-2 max-w-[640px] text-[14.5px] leading-7 text-ink-2">
            题目只来自你本地的课堂笔记；答错会进复盘队列，下次再练。
          </p>
        </div>
        <button type="button" className="btn btn-ghost" onClick={onBack}>
          <ArrowLeft size={15} aria-hidden="true" /> 返回复盘
        </button>
      </section>

      {quiz.error ? (
        <div className="mb-4 rounded-[10px] border border-accent/30 bg-accent-soft/60 px-4 py-3 text-[13px] text-accent-deep" role="alert">
          {quiz.error.message}
          {quiz.error.detail ? `（${quiz.error.detail}）` : ""}
        </div>
      ) : null}

      {quiz.phase === "setup" ? (
        <QuizSetupCard
          scope={scope}
          scopeOptions={scopeOptions}
          last={quiz.last}
          loading={quiz.loading}
          onScopeChange={setScope}
          onStart={() => void quiz.start(scope)}
        />
      ) : null}

      {quiz.phase === "running" && quiz.current ? (
        <div className="quiz-layout">
          <QuizPaper
            question={quiz.current}
            questions={quiz.questions}
            answers={quiz.answers}
            index={quiz.index}
            total={quiz.total}
            selected={quiz.selected}
            record={currentRecord}
            busy={quiz.busy}
            quizTitle={quiz.quiz?.title || "小测"}
            runId={runId}
            onSelect={quiz.chooseOption}
            onSubmit={() => void quiz.submitCurrent()}
            onPrev={quiz.goPrev}
            onNext={handleNext}
            onJump={quiz.jumpTo}
            onOpenSource={onOpenSource}
          />
          <QuizAnswerSheet
            questions={quiz.questions}
            answers={quiz.answers}
            index={quiz.index}
            answeredCount={quiz.answeredCount}
            total={quiz.total}
            busy={quiz.busy}
            onJump={quiz.jumpTo}
            onFinish={quiz.finish}
          />
        </div>
      ) : null}

      {quiz.phase === "running" && quiz.total === 0 ? (
        <section className="quiz-page-card" aria-label="小测为空">
          <p className="quiz-empty">这节笔记里暂时没有足够明确的知识点能出小测，换一节内容更完整的课试试。</p>
          <div className="quiz-actions">
            <button type="button" className="btn btn-ghost" onClick={quiz.restart}>返回重新选择</button>
          </div>
        </section>
      ) : null}

      {quiz.phase === "review" && quiz.reviewCurrent ? (
        <QuizReviewCard
          reviewCurrent={quiz.reviewCurrent}
          reviewIndex={quiz.reviewIndex}
          wrongCount={quiz.wrongItems.length}
          quizTitle={quiz.quiz?.title || "小测"}
          runId={runId}
          answers={quiz.answers}
          onPrev={() => quiz.setReviewIndex(quiz.reviewIndex - 1)}
          onNext={() => {
            if (quiz.reviewIndex + 1 >= quiz.wrongItems.length) {
              quiz.backToSummary();
            } else {
              quiz.setReviewIndex(quiz.reviewIndex + 1);
            }
          }}
          onBack={quiz.backToSummary}
          onOpenSource={onOpenSource}
        />
      ) : null}

      {quiz.phase === "done" ? (
        <QuizSummaryCard
          total={quiz.total}
          correctCount={quiz.correctCount}
          accuracy={quiz.accuracy}
          wrongItems={quiz.wrongItems}
          unansweredItems={quiz.unansweredItems}
          answers={quiz.answers}
          onReview={quiz.openReview}
          onRetake={() => void quiz.start(scope)}
          onBack={onBack}
        />
      ) : null}
    </main>
  );
}
