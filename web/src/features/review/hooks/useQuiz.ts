import { useCallback, useState } from "react";
import {
  createReviewQuiz,
  gradeReviewQuiz,
  type QuizGradeOut,
  type QuizOut,
} from "../../../shared/api/client";
import { toReviewError, type ReviewError } from "../reviewFormat";

export function useQuiz() {
  const [quiz, setQuiz] = useState<QuizOut | null>(null);
  const [index, setIndex] = useState(0);
  const [selected, setSelected] = useState<number | null>(null);
  const [grade, setGrade] = useState<QuizGradeOut | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ReviewError | null>(null);

  const load = useCallback(async (runId = "") => {
    setLoading(true);
    setError(null);
    try {
      const next = await createReviewQuiz(runId);
      setQuiz(next);
      setIndex(0);
      setSelected(null);
      setGrade(null);
    } catch (err) {
      setError(toReviewError(err));
    } finally {
      setLoading(false);
    }
  }, []);

  const question = quiz?.questions?.[index] ?? null;

  const submit = useCallback(async () => {
    if (!quiz || !question || selected === null || busy) return null;
    setBusy(true);
    setError(null);
    try {
      const out = await gradeReviewQuiz({
        run_id: quiz.run_id,
        question_key: question.key,
        selected_index: selected,
      });
      setGrade(out);
      return out;
    } catch (err) {
      setError(toReviewError(err));
      return null;
    } finally {
      setBusy(false);
    }
  }, [busy, question, quiz, selected]);

  const next = useCallback(() => {
    setIndex((value) => value + 1);
    setSelected(null);
    setGrade(null);
  }, []);

  const reset = useCallback(() => {
    setGrade(null);
    setSelected(null);
  }, []);

  return { quiz, question, index, selected, setSelected, grade, loading, busy, error, load, submit, next, reset };
}