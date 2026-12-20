/**
 * P6.3 复盘空间本地契约类型。
 *
 * 后端 /api/v1/review/overview 并行实现中，generated schema 暂未更新；
 * 这里用本地接口 + 服务层 `as unknown as` 读取，旧字段保持兼容。
 */

export interface ReviewAttemptRecord {
  /** ISO 时间，如 2026-12-19T10:24:00 */
  at: string;
  /** remembered / forgot / wrong / mastered … */
  result: string;
}

export interface BankReviewItem {
  // —— 旧 schema 保留字段 ——
  item_key: string;
  question: string;
  answer: string;
  concept: string;
  due_at?: string | null;
  interval_days: number;
  ease: number;
  last_result: string;
  stage: string;
  due_in_days: number;
  source_ref?: string;
  source_run_id?: string;
  source_href?: string;
  source_title?: string;
  created_at?: string;
  updated_at?: string;
  // —— P6.3 新增字段（后端未下发时回退到旧字段）——
  times_reviewed?: number;
  correct_count?: number;
  last_reviewed_at?: string | null;
  next_due_at?: string | null;
  starred?: boolean;
  needs_work?: boolean;
  recent_attempts?: ReviewAttemptRecord[];
}

export interface ReviewStatsLocal {
  pending_count: number;
  due_count: number;
  scheduled_count: number;
  mastered_count: number;
  answered_today: number;
  correct_today: number;
  starred_count?: number;
  needs_work_count?: number;
}

export interface FocusDayLocal {
  date: string;
  minutes: number;
}

export interface StudyBreakdownLocal {
  manual_minutes?: number;
  auto_minutes?: number;
  by_source?: Record<string, number>;
}

export interface FocusStatsLocal {
  today_minutes: number;
  week_minutes: number;
  streak_days: number;
  days: FocusDayLocal[];
  /** 后端契约：manual/auto/by_source 嵌套在 breakdown 下 */
  breakdown?: StudyBreakdownLocal;
  manual_minutes?: number;
  auto_minutes?: number;
  by_source?: Record<string, number>;
}

export interface ReviewOverviewLocal {
  pending: BankReviewItem[];
  mastered: BankReviewItem[];
  /** 新契约：完整题库（bank / all_items 两种命名都兼容） */
  bank?: BankReviewItem[];
  all_items?: BankReviewItem[];
  stats: ReviewStatsLocal;
  focus: FocusStatsLocal;
  weak_concepts: unknown[];
  misconceptions: unknown[];
}

export interface ReviewFlagPayload {
  starred?: boolean;
  needs_work?: boolean;
}

export type StudySource = "classroom" | "review" | "quiz" | "other";

export interface StudyHeartbeatPayload {
  source: StudySource;
  run_id?: string;
  seconds: number;
  client_id: string;
  seq: number;
}

export interface StudyHeartbeatOut {
  ok: boolean;
  accepted_seconds: number;
  today_minutes: number;
}

/** 旧 schema 仍在用的别名，避免散落 import。 */
export type LegacyReviewItem = BankReviewItem;
