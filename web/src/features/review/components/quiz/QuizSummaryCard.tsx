import { ArrowLeft, RotateCcw, X } from "lucide-react";
import type { QuizOut } from "../../../../shared/api/client";
import type { QuizAnswerRecord } from "../../quizRunnerModel";

type QuizQuestion = NonNullable<QuizOut["questions"]>[number];

interface QuizSummaryCardProps {
  total: number;
  correctCount: number;
  accuracy: number;
  wrongItems: QuizQuestion[];
  unansweredItems: QuizQuestion[];
  answers: Record<string, QuizAnswerRecord>;
  onReview: () => void;
  onRetake: () => void;
  onBack: () => void;
}

/** 结果汇总：得分、正确率、错题/未答数、错题清单与错题回看 / 再测 / 返回。 */
export function QuizSummaryCard({
  total,
  correctCount,
  accuracy,
  wrongItems,
  unansweredItems,
  answers,
  onReview,
  onRetake,
  onBack,
}: QuizSummaryCardProps) {
  const allDone = total > 0 && correctCount === total;
  return (
    <section className="quiz-summary-card" aria-label="小测结果汇总">
      <h2 className="font-serif text-[22px] font-bold text-ink">这组小测做完了</h2>
      <div className="quiz-metrics">
        <div className="quiz-metric">
          <strong className="font-serif text-[24px] leading-7 text-ink">{correctCount} / {total}</strong>
          <span className="text-[11.5px] text-ink-3">答对题数</span>
        </div>
        <div className="quiz-metric">
          <strong className="font-serif text-[24px] leading-7 text-green">{accuracy}%</strong>
          <span className="text-[11.5px] text-ink-3">正确率</span>
        </div>
        <div className="quiz-metric">
          <strong className="font-serif text-[24px] leading-7 quiz-wrong-count">{wrongItems.length}</strong>
          <span className="text-[11.5px] text-ink-3">答错题数</span>
        </div>
        <div className="quiz-metric">
          <strong className="font-serif text-[24px] leading-7 text-ink-2">{unansweredItems.length}</strong>
          <span className="text-[11.5px] text-ink-3">未作答题数</span>
        </div>
      </div>

      {wrongItems.length > 0 ? (
        <ul className="quiz-wrong-list">
          {wrongItems.map((question) => {
            const record = answers[question.key];
            return (
              <li key={question.key} className="quiz-wrong-item">
                <span className="quiz-wrong-title">{question.prompt}</span>
                <span className="quiz-wrong-answer">
                  正确答案：{record?.grade.answer_text || "（解析未给出）"}
                </span>
              </li>
            );
          })}
        </ul>
      ) : null}

      {unansweredItems.length > 0 ? (
        <div className="quiz-unanswered-note" role="note">
          还有 {unansweredItems.length} 题没作答，按未掌握处理；下次出题会优先补上这些知识点。
        </div>
      ) : null}

      {allDone ? <p className="quiz-all-correct">全部答对，保持住。</p> : null}

      <div className="quiz-actions">
        <button
          type="button"
          className="btn btn-ghost"
          disabled={wrongItems.length === 0}
          onClick={onReview}
        >
          <X size={15} aria-hidden="true" /> 错题回看
        </button>
        <button type="button" className="btn btn-primary" onClick={onRetake}>
          <RotateCcw size={15} aria-hidden="true" /> 再测一组
        </button>
        <button type="button" className="btn btn-ghost" onClick={onBack}>
          <ArrowLeft size={15} aria-hidden="true" /> 返回复盘
        </button>
      </div>
    </section>
  );
}