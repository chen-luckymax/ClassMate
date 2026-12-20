import { ApiError } from "../../shared/api/client";
import type { BankReviewItem } from "./reviewTypes";

export interface ReviewError {
  message: string;
  detail: string;
}

export function toReviewError(err: unknown): ReviewError {
  const detail =
    err instanceof ApiError
      ? [err.code, err.requestId ? `请求号 ${err.requestId}` : "", `HTTP ${err.status}`]
          .filter(Boolean)
          .join(" · ")
      : err instanceof Error
        ? ""
        : "";
  return {
    message: err instanceof Error ? err.message : "操作失败，请稍后再试。",
    detail,
  };
}

export function isMastered(item: BankReviewItem): boolean {
  return item.last_result === "mastered";
}

export function isDue(item: BankReviewItem, now = Date.now()): boolean {
  if (isMastered(item)) return false;
  if (item.stage === "due") return true;
  const dueAt = item.next_due_at ?? item.due_at;
  if (!dueAt) return true;
  const ts = new Date(dueAt).getTime();
  return Number.isNaN(ts) || ts <= now;
}

export function dueLabel(item: BankReviewItem): string {
  if (isMastered(item)) return "已掌握";
  if (isDue(item)) return "今天该复习";
  const days = item.due_in_days;
  if (!days || days <= 1) return "明天再练";
  return `${days} 天后再练`;
}

export function sourceTitle(item: BankReviewItem): string {
  return item.source_title?.trim() || item.concept?.trim() || "错题回顾";
}

export function resultLabel(result: string): string {
  switch (result) {
    case "remembered":
      return "记住了";
    case "forgot":
      return "还没掌握";
    case "wrong":
      return "答错";
    case "mastered":
      return "已掌握";
    case "just_right":
      return "刚好";
    case "not_understood":
      return "没懂";
    default:
      return result || "未记录";
  }
}

export function timesReviewed(item: BankReviewItem): number {
  if (typeof item.times_reviewed === "number") return item.times_reviewed;
  return item.recent_attempts?.length ?? 0;
}

export function shortDate(value: string | null | undefined): string {
  if (!value) return "";
  return value.length >= 10 ? value.slice(5, 10) : value;
}

export function weekdayLabel(date: string): string {
  const parsed = new Date(`${date}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return date.slice(5);
  return ["日", "一", "二", "三", "四", "五", "六"][parsed.getDay()];
}

export function cleanAnswer(text: string): string {
  return text.replace(/\r\n/g, "\n").trim();
}
