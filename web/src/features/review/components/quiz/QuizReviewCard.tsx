import { ChevronLeft } from "lucide-react";
import type { QuizOut } from "../../../../shared/api/client";
import type { QuizAnswerRecord } from "../../quizRunnerModel";
import { QuizResult } from "../QuizResult";

type QuizQuestion = NonNullable<QuizOut["questions"]>[number];

interface QuizReviewCardProps {
  reviewCurrent: QuizQuestion;
  reviewIndex: number;
  wrongCount: number;
  quizTitle: string;
  runId: string;
  answers: Record<string, QuizAnswerRecord>;
  onPrev: () => void;
  onNext: () => void;
  onBack: () => void;
  onOpenSource: (runId: string) => void;
}

/** 错题回看：逐题展示解析与正误，可上一道 / 下一道或返回结果。 */
export function QuizReviewCard({
  reviewCurrent,
  reviewIndex,
  wrongCount,
  quizTitle,
  runId,
  answers,
  onPrev,
  onNext,
  onBack,
  onOpenSource,
}: QuizReviewCardProps) {
  return (
    <section className="quiz-review-card" aria-label="错题回看">
      <div className="quiz-progress-row">
        <span className="text-[11.5px] font-semibold text-ink-3">
          错题回看 · 第 {reviewIndex + 1} / {wrongCount} 题
        </span>
        <span className="text-[11.5px] text-ink-3">{quizTitle || "小测"}</span>
      </div>
      <p className="mt-3 text-[14.5px] leading-7 text-ink">{reviewCurrent.prompt}</p>
      <QuizResult
        grade={answers[reviewCurrent.key].grade}
        runId={runId}
        last={reviewIndex + 1 >= wrongCount}
        onNext={onNext}
        onOpenSource={onOpenSource}
      />
      <div className="quiz-actions">
        <button
          type="button"
          className="btn btn-ghost"
          disabled={reviewIndex === 0}
          onClick={onPrev}
        >
          <ChevronLeft size={15} aria-hidden="true" /> 上一道
        </button>
        <button type="button" className="btn btn-ghost" onClick={onBack}>
          返回结果
        </button>
      </div>
    </section>
  );
}
