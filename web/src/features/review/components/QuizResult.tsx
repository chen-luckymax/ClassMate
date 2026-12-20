import { BookOpen, Check, X } from "lucide-react";
import type { QuizGradeOut } from "../../../shared/api/client";

interface QuizResultProps {
  grade: QuizGradeOut;
  runId: string;
  last: boolean;
  onNext: () => void;
  onOpenSource: (runId: string) => void;
}

export function QuizResult({ grade, runId, last, onNext, onOpenSource }: QuizResultProps) {
  const toneClass = grade.correct === true ? "correct" : grade.correct === false ? "wrong" : "uncertain";
  const title =
    grade.correct === true
      ? last
        ? "答对了，这组完成"
        : "答对了，马上进入下一题…"
      : grade.correct === false
        ? "这题答错了，看看解析"
        : "这题小页没法确认";
  return (
    <div className={`quiz-result ${toneClass}`} role="status" aria-live="polite">
      <div className={`quiz-result-title flex items-center gap-1.5 text-[13px] font-semibold ${toneClass}`}>
        {grade.correct === true ? <Check size={15} aria-hidden="true" /> : <X size={15} aria-hidden="true" />}
        {title}
      </div>
      {grade.answer_text ? <p className="mt-1 text-[13px] text-ink">正确答案：<b>{grade.answer_text}</b></p> : null}
      <p className="mt-1 text-[13px] leading-6 text-ink-2">{grade.explanation}</p>
      {grade.source_anchor ? <p className="mt-1 text-[11.5px] text-ink-3">出处：{grade.source_anchor}</p> : null}
      <div className="mt-2 flex flex-wrap items-center gap-3">
        {grade.source_href ? (
          <a
            href={grade.source_href}
            className="inline-flex items-center gap-1 text-[12px] font-semibold text-accent hover:text-accent-deep"
            onClick={(event) => { event.preventDefault(); onOpenSource(runId); }}
          >
            <BookOpen size={13} aria-hidden="true" /> 回到原文
          </a>
        ) : null}
        <button type="button" className="btn btn-ghost" onClick={onNext}>
          {last ? "完成这组" : "下一题"}
        </button>
      </div>
    </div>
  );
}
