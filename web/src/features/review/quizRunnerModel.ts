import type { QuizGradeOut, QuizOut } from "../../shared/api/client";

export type QuizPhase = "setup" | "running" | "review" | "done";

export interface QuizAnswerRecord {
  selected: number;
  grade: QuizGradeOut;
}

export interface LastQuizResult {
  total: number;
  correct: number;
  at: string;
  title: string;
}

const LAST_KEY = "classmate.quiz.last";

export function readLastQuizResult(): LastQuizResult | null {
  try {
    const raw = window.localStorage.getItem(LAST_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<LastQuizResult>;
    if (typeof parsed.total !== "number" || typeof parsed.correct !== "number") return null;
    return {
      total: parsed.total,
      correct: parsed.correct,
      at: typeof parsed.at === "string" ? parsed.at : "",
      title: typeof parsed.title === "string" ? parsed.title : "",
    };
  } catch {
    return null;
  }
}

function writeLast(result: LastQuizResult): void {
  try {
    window.localStorage.setItem(LAST_KEY, JSON.stringify(result));
  } catch {
    // 本地存储不可用时不打断小测流程。
  }
}

export function countAnswered(answers: Record<string, QuizAnswerRecord>): number {
  return Object.keys(answers).length;
}

export function countCorrect(answers: Record<string, QuizAnswerRecord>): number {
  return Object.values(answers).filter((record) => record.grade.correct === true).length;
}

export function pickWrongItems<T extends { key: string }>(
  questions: T[],
  answers: Record<string, QuizAnswerRecord>,
): T[] {
  return questions.filter((question) => answers[question.key]?.grade.correct === false);
}

export function pickUnansweredItems<T extends { key: string }>(
  questions: T[],
  answers: Record<string, QuizAnswerRecord>,
): T[] {
  return questions.filter((question) => !answers[question.key]);
}

export function computeAccuracy(correct: number, total: number): number {
  return total > 0 ? Math.round((correct / total) * 100) : 0;
}

export function buildLastResult(quiz: QuizOut, total: number, correct: number): LastQuizResult {
  return {
    total,
    correct,
    at: new Date().toISOString(),
    title: quiz.title || quiz.course || "知识小测",
  };
}

export function persistLast(result: LastQuizResult): void {
  writeLast(result);
}
