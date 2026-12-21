import type { RetellSession } from "../../../shared/api/client";
import type { ChatMessage } from "./chat";

export function formatRetellReply(out: RetellSession): string {
  const feedback = out.feedback?.trim() || "";
  const question = out.question?.trim() || "";
  if (feedback && question) return `${feedback}\n\n${question}`;
  return feedback || question;
}

export function retellMeta(out: RetellSession, prefix = "费曼复述"): string {
  if (out.status === "completed") return `✨ ${prefix} · 讲清楚了`;
  if (out.status === "needs_review") return `${prefix} · 先复习一下`;
  if (out.status === "ended") return `${prefix} · 已结束`;
  const retry = out.attempts > 0 ? ` · 再试一次` : "";
  return `🧠 ${prefix} · 第 ${out.step}/${out.total_steps} 步${retry}`;
}

export function retellPendingPet(id: number, meta: string): ChatMessage {
  return { id, role: "pet", text: "", meta, pending: true, grounded: false, mode: "retell" };
}

export function applyRetellResult(prev: ChatMessage[], petId: number, out: RetellSession): ChatMessage[] {
  return prev.map((message) =>
    message.id === petId
      ? {
          ...message,
          text: formatRetellReply(out),
          meta: retellMeta(out),
          pending: false,
          error: false,
          grounded: false,
          mode: "retell",
          concept: out.concept,
          explanationId: message.explanationId,
        }
      : message,
  );
}

export function applyRetellFailure(prev: ChatMessage[], petId: number, message: string): ChatMessage[] {
  return prev.map((item) =>
    item.id === petId ? { ...item, text: message, meta: "小页 · 复述没接上", pending: false, error: true } : item,
  );
}

export function retellBannerLabel(out: RetellSession | null): string {
  if (!out?.can_continue) return "";
  return `费曼复述进行中 · 第 ${out.step}/${out.total_steps} 步 · 用你自己的话讲给小页听`;
}