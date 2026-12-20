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

const GENERIC_CONCEPTS = new Set([
  "",
  "小测",
  "小测题",
  "小测题目",
  "本节练习",
  "练习",
  "练习题",
  "错题练习",
  "课堂练习",
  "课后练习",
  "综合练习",
  "动手练习",
  "上手练习",
  "试一试",
  "改了会怎样",
  "为什么这样",
  "怎么写",
  "什么时候用",
  "会踩的坑",
  "易错",
  "易错点",
  "注意",
  "记住",
  "运行结果",
  "改后运行结果",
  "改后输出",
  "输出",
  "图",
  "笔记正文",
  "笔记要点",
  "核心概念",
  "未分类",
  "依据课程",
  "示例",
  "代码示例",
  "改这里",
  "这一行",
]);

/** Whether a concept chip is a real knowledge point rather than quiz/section chrome. */
export function isMeaningfulConcept(value: string | null | undefined): boolean {
  const text = String(value ?? "").trim();
  if (!text || text.length > 24) return false;
  if (GENERIC_CONCEPTS.has(text)) return false;
  if (/^第\s*\d+\s*(?:段|节|章|步|题|部分)/.test(text)) return false;
  if (/^(?:练习|小测|本节)\s*\d+$/.test(text)) return false;
  return true;
}

export function meaningfulConcepts(values: Array<string | null | undefined>): string[] {
  return Array.from(
    new Set(values.map((value) => String(value ?? "").trim()).filter((value) => isMeaningfulConcept(value))),
  );
}

interface EpisodeLabelFields {
  title?: string;
  display_title?: string;
  run_id?: string;
}

/**
 * Quiz scope label: just the episode number + its own topic, e.g.
 * "第17集 · 结构体tag". Course names are long and repeated on every episode;
 * including them produced four identical truncated rows.
 */
export function episodeOptionLabel(courseTitle: string, episode: EpisodeLabelFields): string {
  const course = String(courseTitle || "").trim();
  const rawTitle = String(episode.title || "").trim();
  let base = String(episode.display_title || "").trim() || rawTitle;
  if (course && base.startsWith(course)) base = base.slice(course.length).trim();
  if (course && base.startsWith(course)) base = base.slice(course.length).trim();

  let number = "";
  const fromDisplay = base.match(/^(\d{1,3})\s*[.、．]\s*/);
  if (fromDisplay) {
    number = fromDisplay[1];
    base = base.slice(fromDisplay[0].length).trim();
  }
  const fromTitle =
    rawTitle.match(/(?:^|\s)p\s*(\d{1,3})(?=\b|\s)/i) ||
    rawTitle.match(/第\s*(\d{1,3})\s*[集节讲]/) ||
    base.match(/[（(]?\s*p\s*(\d{1,3})\s*[)）]?/i);
  if (!number && fromTitle) number = fromTitle[1];
  base = base.replace(/(?:^|\s)p\s*\d{1,3}\b\s*/i, "").trim();
  base = base.replace(/^第\s*\d{1,3}\s*[集节讲]\s*[·.\-—:]?\s*/, "").trim();
  base = base.replace(/^[·.\-—:]\s*/, "").trim();
  const topic = base || String(episode.display_title || "").trim() || rawTitle || String(episode.run_id || "");
  return number ? `第${number}集 · ${topic}` : topic;
}
