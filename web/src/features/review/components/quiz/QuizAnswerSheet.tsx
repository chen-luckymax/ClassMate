import type { QuizOut } from "../../../../shared/api/client";
import type { QuizAnswerRecord } from "../../quizRunnerModel";

type QuizQuestion = NonNullable<QuizOut["questions"]>[number];

interface QuizAnswerSheetProps {
  questions: QuizQuestion[];
  answers: Record<string, QuizAnswerRecord>;
  index: number;
  answeredCount: number;
  total: number;
  busy?: boolean;
  onJump: (index: number) => void;
  onFinish: () => void;
}

/** 答题卡：题号格、已答对错标记、当前题高亮与交卷入口。 */
export function QuizAnswerSheet({
  questions,
  answers,
  index,
  answeredCount,
  total,
  busy = false,
  onJump,
  onFinish,
}: QuizAnswerSheetProps) {
  return (
    <aside className="quiz-answer-card" aria-label="答题卡">
      <h3 className="font-serif text-[16px] font-bold text-ink">答题卡</h3>
      <p className="mt-1 text-[12px] text-ink-3">已答 {answeredCount} / {total}</p>
      <div className="quiz-grid">
        {questions.map((question, questionIndex) => {
          const record = answers[question.key];
          const tone = record
            ? record.grade.correct === true
              ? "answered correct"
              : record.grade.correct === false
                ? "answered wrong"
                : "answered uncertain"
            : "";
          const stateLabel = record
            ? record.grade.correct === true
              ? "答对"
              : record.grade.correct === false
                ? "答错"
                : "待确认"
            : "未答";
          return (
            <button
              key={question.key}
              type="button"
              className={`quiz-grid-cell${questionIndex === index ? " current" : ""} ${tone}`}
              aria-label={`第 ${questionIndex + 1} 题，${stateLabel}`}
              aria-current={questionIndex === index ? "step" : undefined}
              title={`第 ${questionIndex + 1} 题 · ${stateLabel}`}
              onClick={() => onJump(questionIndex)}
            >
              {questionIndex + 1}
            </button>
          );
        })}
      </div>
      <p className="quiz-grid-legend" aria-hidden="true">
        <span><i className="quiz-legend-dot correct" />答对</span>
        <span><i className="quiz-legend-dot wrong" />答错</span>
      </p>
      <button
        type="button"
        className="btn btn-primary quiz-finish"
        disabled={busy}
        onClick={onFinish}
      >
        {busy ? "批改中…" : "交卷并查看结果"}
      </button>
    </aside>
  );
}