import { ApiError, request } from "./http";
import type {
  ChatHistory,
  Course,
  ExplanationPreferences,
  ExplanationPreferencesPatch,
  Health,
  Job,
  LearnerMe,
  LearnerSignalOut,
  Note,
  Preferences,
  QuizGradeOut,
  QuizOut,
  RetellSession,
  ReviewAttemptOut,
  ReviewItem,
  ReviewOverview,
  SignalName,
  Today,
} from "./types";

/** P6.3 复盘标记 / 学习心跳请求（后端并行实现中，先用本地结构）。 */
export interface ReviewFlagRequest {
  starred?: boolean;
  needs_work?: boolean;
}

export interface StudyHeartbeatRequest {
  source: string;
  run_id?: string;
  seconds: number;
  client_id: string;
  seq: number;
}

export interface StudyHeartbeatResponse {
  ok: boolean;
  accepted_seconds: number;
  today_minutes: number;
}

export { ApiError } from "./http";
export { streamExplanation } from "./sse";
export type * from "./types";
export type {
  ExplanationStreamHandlers,
  ExplanationStreamStart,
  ExplanationStreamStatus,
} from "./sse";

export function fetchToday(signal?: AbortSignal): Promise<Today> {
  return request<Today>("/api/v1/today", { signal });
}

export function fetchCourses(signal?: AbortSignal): Promise<{ courses: Course[] }> {
  return request<{ courses: Course[] }>("/api/v1/courses", { signal });
}

export function fetchPreferences(signal?: AbortSignal): Promise<Preferences> {
  return request<Preferences>("/api/v1/learner/preferences", { signal });
}

export function patchPreferences(patch: Partial<Preferences>, signal?: AbortSignal): Promise<Preferences> {
  return request<Preferences>("/api/v1/learner/preferences", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
    signal,
  });
}

export function fetchExplanationPrefs(signal?: AbortSignal): Promise<ExplanationPreferences> {
  return request<ExplanationPreferences>("/api/v1/learner/explanation-preferences", { signal });
}

export function patchExplanationPrefs(
  patch: ExplanationPreferencesPatch,
  signal?: AbortSignal,
): Promise<ExplanationPreferences> {
  return request<ExplanationPreferences>("/api/v1/learner/explanation-preferences", {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
    signal,
  });
}

export function fetchHealth(signal?: AbortSignal): Promise<Health> {
  return request<Health>("/api/v1/health", { signal });
}

export type IngestionScenario = "general" | "course" | "meeting" | "training";

export interface IngestionPayload {
  source: string;
  mode: "run" | "quick";
  scenario?: IngestionScenario;
  idempotency_key?: string;
}

export function createIngestion(payload: IngestionPayload, signal?: AbortSignal): Promise<Job> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (payload.idempotency_key) headers["Idempotency-Key"] = payload.idempotency_key;
  return request<Job>("/api/v1/ingestions", {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
    signal,
  });
}

export function fetchJob(jobId: string, signal?: AbortSignal): Promise<Job> {
  return request<Job>(`/api/v1/jobs/${encodeURIComponent(jobId)}`, { signal });
}

export function fetchNote(runId: string, signal?: AbortSignal): Promise<Note> {
  return request<Note>(`/api/v1/notes/${encodeURIComponent(runId)}`, { signal });
}

/** Shared chat transcript persisted in SQLite (same history as the desktop pet). */
export function fetchChatHistory(runId: string, limit = 200, signal?: AbortSignal): Promise<ChatHistory> {
  const query = new URLSearchParams({ run_id: runId, limit: String(limit) });
  return request<ChatHistory>(`/api/v1/chat?${query.toString()}`, { signal });
}

export interface RetellStartInput {
  run_id: string;
  concept?: string;
  explanation_id?: string;
  source_text?: string;
  use_model?: boolean;
}

export function startRetell(payload: RetellStartInput, signal?: AbortSignal): Promise<RetellSession> {
  return request<RetellSession>("/api/v1/retell/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export function answerRetell(sessionId: string, answer: string, useModel = true, signal?: AbortSignal): Promise<RetellSession> {
  return request<RetellSession>(`/api/v1/retell/${encodeURIComponent(sessionId)}/answer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ answer, use_model: useModel }),
    signal,
  });
}

export function endRetell(sessionId: string): Promise<RetellSession> {
  return request<RetellSession>(`/api/v1/retell/${encodeURIComponent(sessionId)}/end`, { method: "POST" });
}

export function fetchActiveRetell(runId: string, signal?: AbortSignal): Promise<RetellSession | null> {
  const query = new URLSearchParams({ run_id: runId });
  return request<RetellSession | null>(`/api/v1/retell/active?${query.toString()}`, { signal });
}

export function fetchLearnerMe(signal?: AbortSignal): Promise<LearnerMe> {
  return request<LearnerMe>("/api/v1/learner/me", { signal });
}

export interface SignalPayload {
  concept: string;
  signal: SignalName;
  source_ref?: string;
  media_id?: string;
  score?: number;
  detail?: Record<string, unknown>;
  misconception_text?: string;
}

export function postSignal(payload: SignalPayload, signal?: AbortSignal): Promise<LearnerSignalOut> {
  return request<LearnerSignalOut>("/api/v1/learner/signals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal,
  });
}

export function fetchReview(signal?: AbortSignal): Promise<ReviewOverview> {
  return request<ReviewOverview>("/api/v1/review", { signal });
}

/** P6.3 复盘概览：优先新契约 /review/overview，404 时回退旧 /review。 */
export async function fetchReviewOverview(signal?: AbortSignal): Promise<ReviewOverview> {
  try {
    return await request<ReviewOverview>("/api/v1/review/overview", { signal });
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      return request<ReviewOverview>("/api/v1/review", { signal });
    }
    throw err;
  }
}

export function postReviewAttempt(itemKey: string, result: "remembered" | "forgot"): Promise<ReviewAttemptOut> {
  return request<ReviewAttemptOut>(`/api/v1/review/items/${encodeURIComponent(itemKey)}/attempt`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ result }),
  });
}

export function postReviewMastered(itemKey: string, mastered = true): Promise<ReviewItem> {
  return request<ReviewItem>(`/api/v1/review/items/${encodeURIComponent(itemKey)}/mastered`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mastered }),
  });
}

/** P6.3 标记重点 / 没懂（幂等部分更新）。 */
export function postReviewFlag(itemKey: string, payload: ReviewFlagRequest): Promise<ReviewItem> {
  return request<ReviewItem>(`/api/v1/review/items/${encodeURIComponent(itemKey)}/flag`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

/** P6.3 学习心跳；leave 时用 keepalive 尽量把余量 flush 上去。 */
export function postStudyHeartbeat(
  payload: StudyHeartbeatRequest,
  keepalive = false,
): Promise<StudyHeartbeatResponse> {
  return request<StudyHeartbeatResponse>("/api/v1/study/heartbeat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    keepalive,
  });
}

export function createReviewQuiz(runId = ""): Promise<QuizOut> {
  return request<QuizOut>("/api/v1/review/quiz", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ run_id: runId }),
  });
}

export function gradeReviewQuiz(payload: {
  run_id: string;
  question_key: string;
  selected_index: number;
}): Promise<QuizGradeOut> {
  return request<QuizGradeOut>("/api/v1/review/quiz/grade", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}