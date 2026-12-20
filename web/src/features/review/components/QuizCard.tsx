import { useEffect, useMemo, useState } from "react";
import { BookOpen, ChevronDown } from "lucide-react";
import type { Course } from "../../../shared/api/client";
import { studySourceOverride } from "../../../shared/hooks/useStudyTimer";
import { useQuiz } from "../hooks/useQuiz";
import { QuizOptions } from "./QuizOptions";
import { QuizResult } from "./QuizResult";

interface QuizCardProps {
  courses: Course[];
  onOpenSource: (runId: string) => void;
}

export function QuizCard({ courses, onOpenSource }: QuizCardProps) {
  const { quiz, question, index, selected, setSelected, grade, loading, busy, error, load, submit, next } = useQuiz();
  const [runId, setRunId] = useState("");
  const [pickerOpen, setPickerOpen] = useState(false);
  const [score, setScore] = useState({ done: 0, correct: 0 });
  const questions = quiz?.questions ?? [];
  const done = questions.length > 0 && index >= questions.length;

  useEffect(() => {
    studySourceOverride.current = quiz ? "quiz" : null;
    return () => {
      studySourceOverride.current = null;
    };
  }, [quiz]);

  const options = useMemo(() => {
    const flat = courses.flatMap((course) =>
      (course.episodes ?? []).filter((episode) => episode.has_note).map((episode) => ({
        runId: episode.run_id,
        label: `${course.title} · ${episode.title}`,
      })),
    );
    return flat.filter((item, i) => flat.findIndex((other) => other.runId === item.runId) === i);
  }, [courses]);
  const current = options.find((item) => item.runId === runId);

  const start = async () => {
    setScore({ done: 0, correct: 0 });
    setPickerOpen(false);
    await load(runId);
  };

  const handleSubmit = async () => {
    const out = await submit();
    if (out) setScore((value) => ({ done: value.done + 1, correct: value.correct + (out.correct === true ? 1 : 0) }));
  };

  const progress = questions.length > 0 ? Math.round((index / questions.length) * 100) : 0;

  return (
    <article className="quiz-card" aria-label="知识小测">
      <header className="quiz-head">
        <span className="quiz-head-icon"><BookOpen size={17} aria-hidden="true" /></span>
        <span>
          <h2 className="font-serif text-[19px] font-bold text-ink">知识小测</h2>
          <span className="text-[12px] text-ink-3">只考笔记里写明的内容</span>
        </span>
      </header>

      {error ? <p className="quiz-error">{error.message}</p> : null}

      {(!quiz || questions.length === 0) && !done ? (
        <div className="quiz-setup">
          <div className="quiz-picker">
            <button type="button" className="quiz-picker-button" onClick={() => setPickerOpen((v) => !v)} aria-haspopup="listbox">
              <span className="min-w-0 truncate">{current?.label ?? "最近有笔记的一节"}</span>
              <ChevronDown size={15} aria-hidden="true" />
            </button>
            {pickerOpen ? (
              <div className="quiz-menu" role="listbox">
                <button type="button" className="quiz-menu-item" onClick={() => { setRunId(""); setPickerOpen(false); }}>
                  最近有笔记的一节
                </button>
                {options.map((item) => (
                  <button
                    key={item.runId}
                    type="button"
                    className="quiz-menu-item"
                    role="option"
                    aria-selected={item.runId === runId}
                    onClick={() => { setRunId(item.runId); setPickerOpen(false); }}
                  >
                    {item.label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          <button type="button" className="btn btn-primary" disabled={loading} onClick={() => void start()}>
            {loading ? "出题中…" : quiz ? "换一组" : "开始小测"}
          </button>
        </div>
      ) : null}

      {quiz && questions.length === 0 && !done ? (
        <p className="quiz-empty">这节笔记里暂时没有足够明确的知识点能出小测，换一节内容更完整的课试试。</p>
      ) : null}

      {question && !done ? (
        <div className="quiz-body">
          <div className="quiz-progress-row">
            <span className="text-[11.5px] font-semibold text-ink-3">第 {index + 1} / {questions.length} 题</span>
            <span className="text-[11.5px] text-ink-3">{quiz?.title || "小测"}</span>
          </div>
          <div className="quiz-progress" aria-hidden="true">
            <div className="quiz-progress-fill" style={{ width: `${progress}%` }} />
          </div>
          <p className="mt-3 text-[14.5px] leading-7 text-ink">{question.prompt}</p>
          {question.certainty !== "confirmed" ? (
            <p className="mt-1 text-[12px] text-gold">{question.reason || "这题笔记依据不足，批改时会如实说明。"}</p>
          ) : null}
          <QuizOptions
            options={question.options ?? []}
            selected={selected}
            answerIndex={grade ? (grade.answer_index ?? null) : null}
            locked={Boolean(grade) || busy}
            onSelect={setSelected}
          />
          {!grade ? (
            <div className="mt-3">
              <button type="button" className="btn btn-primary" disabled={selected === null || busy} onClick={() => void handleSubmit()}>
                {busy ? "批改中…" : "提交答案"}
              </button>
            </div>
          ) : (
            <QuizResult
              grade={grade}
              runId={quiz?.run_id ?? ""}
              last={index + 1 >= questions.length}
              onNext={next}
              onOpenSource={onOpenSource}
            />
          )}
        </div>
      ) : null}

      {done ? (
        <div className="quiz-summary">
          <p className="text-[14px] font-semibold text-green">这组小测做完了：答对 {score.correct} / {score.done} 题。</p>
          <button type="button" className="btn btn-ghost mt-2" onClick={() => void start()}>再来一组</button>
        </div>
      ) : null}
    </article>
  );
}
