import type { components } from "../api/generated/schema";

export type Today = components["schemas"]["TodayOut"];
export type Course = components["schemas"]["CourseOut"];
export type Episode = components["schemas"]["EpisodeOut"];
export type ContinueItem = components["schemas"]["ContinueOut"];
export type PlanItem = components["schemas"]["PlanItemOut"];
export type Stats = components["schemas"]["StatsOut"];
export type Preferences = components["schemas"]["PreferencesOut"];
export type Health = components["schemas"]["HealthResponse"];
export type Job = components["schemas"]["JobOut"];
export type JobStage = components["schemas"]["StageOut"];
export type Note = components["schemas"]["NoteOut"];
export type NoteSection = components["schemas"]["NoteSectionOut"];
export type NoteCue = components["schemas"]["NoteCueOut"];
export type FocusCaptureOut = components["schemas"]["FocusCaptureOut"];
export type Anchor = components["schemas"]["AnchorOut"];
export type Explanation = components["schemas"]["ExplanationOut"];
export type ChatMessageRecord = components["schemas"]["ChatMessageOut"];
export type ChatHistory = components["schemas"]["ChatHistoryOut"];
export type RetellSession = components["schemas"]["RetellOut"];
export type ExplanationRequest = components["schemas"]["ExplanationRequest"] & { image?: string };
export type ExplanationPreferences = components["schemas"]["ExplanationPreferencesOut"];
export type ExplanationPreferencesPatch = components["schemas"]["ExplanationPreferencesPatch"];
export type LearnerMe = components["schemas"]["LearnerMeOut"];
export type LearnerSignalOut = components["schemas"]["LearnerSignalOut"];
export type ReviewItem = components["schemas"]["ReviewItemOut"];
export type ReviewOverview = components["schemas"]["ReviewOverviewOut"];
export type ReviewStats = components["schemas"]["ReviewStatsOut"];
export type ReviewFocus = components["schemas"]["FocusStatsOut"];
export type ReviewFocusDay = components["schemas"]["FocusDayOut"];
export type ReviewAttemptOut = components["schemas"]["ReviewAttemptOut"];
export type QuizOut = components["schemas"]["QuizOut"];
export type QuizQuestion = components["schemas"]["QuizQuestionOut"];
export type QuizGradeOut = components["schemas"]["QuizGradeOut"];
export type SignalName =
  | "correct"
  | "wrong"
  | "just_right"
  | "too_fast"
  | "not_understood"
  | "self_check_pass"
  | "self_check_fail";