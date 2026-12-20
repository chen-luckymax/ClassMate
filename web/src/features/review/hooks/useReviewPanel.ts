import { useCallback, useState } from "react";

/** 复盘页内的小测路由与「薄弱点 → 题库概念筛选」联动状态。 */
export function useReviewPanel() {
  const [quizOpen, setQuizOpen] = useState(false);
  const [quizScope, setQuizScope] = useState("");
  const [practiceConcept, setPracticeConcept] = useState("");

  const openQuiz = useCallback((scopeRunId: string) => {
    setQuizScope(scopeRunId);
    setQuizOpen(true);
  }, []);

  const closeQuiz = useCallback(() => setQuizOpen(false), []);

  const practiceConceptFor = useCallback((concept: string) => {
    setPracticeConcept(concept);
    document.getElementById("review-bank")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, []);

  const clearPracticeConcept = useCallback(() => setPracticeConcept(""), []);

  return {
    quizOpen,
    quizScope,
    practiceConcept,
    openQuiz,
    closeQuiz,
    practiceConceptFor,
    clearPracticeConcept,
  };
}
