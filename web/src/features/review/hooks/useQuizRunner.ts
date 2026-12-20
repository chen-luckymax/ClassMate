import { useMemo, useState } from "react";
import { createReviewQuiz, gradeReviewQuiz, type QuizOut } from "../../../shared/api/client";
import { toReviewError, type ReviewError } from "../reviewFormat";
import { buildLastResult, computeAccuracy, countAnswered, countCorrect, pickUnansweredItems, pickWrongItems, persistLast, readLastQuizResult, type QuizAnswerRecord, type QuizPhase, type LastQuizResult } from "../quizRunnerModel";
import { useAutoAdvance } from "./useQuizAutoAdvance";

/**
 * 独立小测页的状态机：选范围 → 逐题作答 → 提交看解析 → 汇总 / 错题回看 / 再测。
 * 派生计算与上次成绩读写在 quizRunnerModel.ts；离开页面后状态随组件卸载清空。
 */
export function useQuizRunner() {
  const [phase, setPhase] = useState<QuizPhase>("setup");
  const [runId, setRunId] = useState("");
  const [quiz, setQuiz] = useState<QuizOut | null>(null);
  const [index, setIndex] = useState(0);
  const [reviewIndex, setReviewIndex] = useState(0);
  const [selected, setSelected] = useState<number | null>(null);
  const [answers, setAnswers] = useState<Record<string, QuizAnswerRecord>>({});
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ReviewError | null>(null);
  const [last, setLast] = useState<LastQuizResult | null>(() => readLastQuizResult());
  const autoAdvance = useAutoAdvance();

  const questions = useMemo(() => quiz?.questions ?? [], [quiz]);
  const total = questions.length;
  const current = phase === "review" ? null : questions[index] ?? null;

  const answeredCount = useMemo(() => countAnswered(answers), [answers]);
  const correctCount = useMemo(() => countCorrect(answers), [answers]);
  const wrongItems = useMemo(() => pickWrongItems(questions, answers), [questions, answers]);
  const unansweredItems = useMemo(() => pickUnansweredItems(questions, answers), [questions, answers]);
  const accuracy = computeAccuracy(correctCount, total);
const cancelAutoAdvance = autoAdvance.cancel;

  async function start(scopeRunId: string) {
    cancelAutoAdvance();
    setLoading(true);
    setError(null);
    try {
      const next = await createReviewQuiz(scopeRunId);
      setQuiz(next);
      setRunId(scopeRunId);
      setIndex(0);
      setReviewIndex(0);
      setSelected(null);
      setAnswers({});
      setPhase("running");
    } catch (err) {
      setError(toReviewError(err));
    } finally {
      setLoading(false);
    }
  }

  function chooseOption(optionIndex: number) {
    if (busy || !current || answers[current.key]) return; // 已提交，锁定选项
    setSelected(optionIndex);
  }

  async function submitCurrent() {
    if (!quiz || !current || selected === null || busy) return null;
    cancelAutoAdvance();
    setBusy(true);
    setError(null);
    const submittedIndex = index;
    try {
      const grade = await gradeReviewQuiz({
        run_id: quiz.run_id,
        question_key: current.key,
        selected_index: selected,
      });
      setAnswers((prev) => ({ ...prev, [current.key]: { selected, grade } }));
      // 答对后短暂停留展示绿色结果，再自动进入下一题；最后一题不自动跳。
      if (grade.correct === true && submittedIndex < total - 1) {
        autoAdvance.schedule(() => {
          setIndex((value) => (value === submittedIndex ? submittedIndex + 1 : value));
          setSelected(null);
        });
      }
      return grade;
    } catch (err) {
      setError(toReviewError(err));
      return null;
    } finally {
      setBusy(false);
    }
  }

  function goPrev() {
    cancelAutoAdvance();
    setIndex((value) => Math.max(0, value - 1));
    setSelected(null);
  }

  function goNext() {
    cancelAutoAdvance();
    setIndex((value) => Math.min(total - 1, value + 1));
    setSelected(null);
  }

  function jumpTo(questionIndex: number) {
    if (questionIndex < 0 || questionIndex >= total) return;
    cancelAutoAdvance();
    setIndex(questionIndex);
    setSelected(answers[questions[questionIndex]?.key ?? ""]?.selected ?? null);
  }

  function finish() {
    if (busy) return;
    cancelAutoAdvance();
    setPhase("done");
    if (quiz) {
      const result = buildLastResult(quiz, total, correctCount);
      setLast(result);
      persistLast(result);
    }
  }

  function openReview() {
    if (wrongItems.length === 0) return;
    cancelAutoAdvance();
    setReviewIndex(0);
    setPhase("review");
  }

  function backToSummary() {
    setPhase("done");
  }

  function restart() {
    cancelAutoAdvance();
    setQuiz(null);
    setIndex(0);
    setReviewIndex(0);
    setSelected(null);
    setAnswers({});
    setError(null);
    setPhase("setup");
  }

  const reviewCurrent = wrongItems[reviewIndex] ?? null;

  return {
    phase, runId, quiz, questions, total, index, current, selected, answers,
    busy, loading, error, last, answeredCount, correctCount, wrongItems,
    unansweredItems, accuracy, reviewCurrent, reviewIndex, start, chooseOption,
    submitCurrent, goPrev, goNext, jumpTo, finish, openReview, backToSummary,
    restart, setReviewIndex,
  };
}