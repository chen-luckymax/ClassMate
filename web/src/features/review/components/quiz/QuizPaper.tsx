import { ChevronLeft, ChevronRight } from "lucide-react";
import type { QuizOut } from "../../../../shared/api/client";
import type { QuizAnswerRecord } from "../../quizRunnerModel";
import { QuizOptions } from "../QuizOptions";
import { QuizResult } from "../QuizResult";

type QuizQuestion = NonNullable<QuizOut["questions"]>[number];

interface QuizPaperProps {
  question: QuizQuestion;
  questions: QuizQuestion[];
  answers: Record<string, QuizAnswerRecord>;
  index: number;
  total: number;
  selected: number | null;
  record?: QuizAnswerRecord;
  busy: boolean;
  quizTitle: string;
  runId: string;
  onSelect: (index: number) => void;
  onSubmit: () => void;
  onPrev: () => void;
  onNext: () => void;
  onJump: (index: number) => void;
  onOpenSource: (runId: string) => void;
}

function statusOf(record?: QuizAnswerRecord): "correct" | "wrong" | "unanswered" | "uncertain" {
  if (!record) return "unanswered";
  if (record.grade.correct === true) return "correct";
  if (record.grade.correct === false) return "wrong";
  return "uncertain";
}

const STATUS_LABEL: Record<string, string> = {
  correct: "答对",
  wrong: "答错",
  unanswered: "未答",
  uncertain: "待确认",
};

/** 做题区：可点击的对错进度块、题干、选项、提交后解析与上一题 / 下一题。 */
export function QuizPaper({
  question,
  questions,
  answers,
  index,
  total,
  selected,
  record,
  busy,
  quizTitle,
  runId,
  onSelect,
  onSubmit,
  onPrev,
  onNext,
  onJump,
  onOpenSource,
}: QuizPaperProps) {
  const steps = questions.length > 0 ? questions : [question];
  return (
    <section className="quiz-question-card" aria-label="做题区">
      <div className="quiz-progress-row">
        <span className="text-[11.5px] font-semibold text-ink-3">
          第 {index + 1} / {total} 题
        </span>
        <span className="text-[11.5px] text-ink-3">{quizTitle || "小测"}</span>
      </div>
      <div className="quiz-progress-steps" aria-label="题目进度，点击可跳到对应题">
        {steps.map((item, stepIndex) => {
          const status = statusOf(answers[item.key]);
          const active = stepIndex === index;
          return (
            <button
              key={item.key}
              type="button"
              className={`quiz-progress-step ${status}${active ? " current" : ""}`}
              aria-label={`跳到第 ${stepIndex + 1} 题，${STATUS_LABEL[status]}`}
              aria-current={active ? "step" : undefined}
              title={`第 ${stepIndex + 1} 题 · ${STATUS_LABEL[status]}`}
              onClick={() => onJump(stepIndex)}
            />
          );
        })}
      </div>
      <div className="quiz-progress-legend" aria-hidden="true">
        <span><i className="quiz-legend-dot correct" />答对</span>
        <span><i className="quiz-legend-dot wrong" />答错</span>
        <span><i className="quiz-legend-dot current" />当前</span>
        <span><i className="quiz-legend-dot unanswered" />未答</span>
      </div>
      <p className="mt-3 text-[14.5px] leading-7 text-ink">{question.prompt}</p>
      {question.certainty !== "confirmed" ? (
        <p className="mt-1 text-[12px] text-gold">{question.reason || "这题笔记依据不足，批改时会如实说明。"}</p>
      ) : null}

      <QuizOptions
        options={question.options ?? []}
        selected={selected}
        answerIndex={record ? (record.grade.answer_index ?? null) : null}
        locked={Boolean(record) || busy}
        onSelect={onSelect}
      />

      {record ? (
        <QuizResult
          grade={record.grade}
          runId={runId}
          last={index + 1 >= total}
          onNext={onNext}
          onOpenSource={onOpenSource}
        />
      ) : (
        <div className="quiz-actions">
          <button type="button" className="btn btn-ghost" disabled={index === 0} onClick={onPrev}>
            <ChevronLeft size={15} aria-hidden="true" /> 上一题
          </button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={selected === null || busy}
            onClick={onSubmit}
          >
            {busy ? "批改中…" : "提交答案"}
          </button>
          <button
            type="button"
            className="btn btn-ghost"
            disabled={index + 1 >= total}
            onClick={onNext}
          >
            下一题 <ChevronRight size={15} aria-hidden="true" />
          </button>
        </div>
      )}
    </section>
  );
}