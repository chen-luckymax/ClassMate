import type { Anchor, ChatHistory, ChatMessageRecord } from "../../../shared/api/client";
import { fetchChatHistory } from "../../../shared/api/client";
import type { ChatMessage, FocusContext } from "./chat";

export const HISTORY_TURN_LIMIT = 8;
export const HISTORY_CONTENT_LIMIT = 400;

export interface RestoredChat {
  messages: ChatMessage[];
  nextId: number;
}

function wireFocusContext(value: unknown): FocusContext | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  const sectionId = typeof raw.section_id === "string" ? raw.section_id : "";
  if (!sectionId) return null;
  return {
    sectionId,
    sectionTitle: typeof raw.section_title === "string" ? raw.section_title : "",
    sectionStart: typeof raw.section_start === "number" ? raw.section_start : null,
    sectionEnd: typeof raw.section_end === "number" ? raw.section_end : null,
  };
}

function asText(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asNumberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function restoredPetMeta(record: ChatMessageRecord, meta: Record<string, unknown>): string {
  if (meta.stopped) return "小页 · 已停止生成";
  if (meta.error) return "小页 · 这次没答上来";
  const mode = asText(meta.mode);
  const degraded = Boolean(meta.degraded);
  if (degraded) return "小页 · 模型不可用，已用支架讲解";
  if (mode === "model") return "小页 · 结合这一节讲解";
  if (mode === "vision") return "小页 · 看图回答";
  if (mode === "chat") return "小页 · 随便聊聊";
  if (mode === "scaffold") {
    return Boolean(meta.grounded) ? "小页 · 支架讲解" : "小页 · 没找到直接证据";
  }
  return record.source ? `小页 · ${record.source}` : "小页";
}

/** Map persisted SQLite rows back into the classroom ChatMessage shape. */
export function restoreChatMessages(history: ChatHistory): RestoredChat {
  const messages: ChatMessage[] = [];
  let nextId = 0;
  for (const record of history.messages ?? []) {
    nextId = Math.max(nextId, record.id);
    const meta = (record.meta ?? {}) as Record<string, unknown>;
    const focusContext = wireFocusContext(meta.focus_context);
    const playhead = asNumberOrNull(meta.playhead) ?? asNumberOrNull(meta.t);
    if (record.role === "user") {
      messages.push({
        id: record.id,
        role: "user",
        text: record.content,
        meta: "你",
        concept: asText(meta.concept),
        focusText: asText(meta.focus_text),
        focusContext,
        playhead,
        excerpts: [],
        term: "",
      });
      continue;
    }
    const pending = false;
    const error = Boolean(meta.error);
    const stopped = Boolean(meta.stopped);
    if (!record.content && !error && !stopped) continue;
    const anchors = Array.isArray(meta.anchors) ? (meta.anchors as Anchor[]) : [];
    messages.push({
      id: record.id,
      role: "pet",
      text: record.content,
      meta: restoredPetMeta(record, meta),
      anchors,
      grounded: Boolean(meta.grounded),
      mode: asText(meta.mode) || "scaffold",
      degraded: Boolean(meta.degraded),
      explanationId: asText(meta.explanation_id) || undefined,
      pending,
      error,
      concept: asText(meta.concept),
      level: asText(meta.level),
      strategy: asText(meta.strategy),
      sourceKind: asText(meta.source_kind),
      focusText: asText(meta.focus_text),
      focusContext,
      playhead,
    });
  }
  return { messages, nextId };
}

/** Fetch and restore the shared transcript; returns null when empty/cancelled. */
export async function loadRestoredChat(
  runId: string,
  isCancelled: () => boolean,
): Promise<RestoredChat | null> {
  try {
    const history = await fetchChatHistory(runId);
    if (isCancelled()) return null;
    const restored = restoreChatMessages(history);
    return restored.messages.length ? restored : null;
  } catch {
    return null;
  }
}

/**
 * Bounded history sent to the tutor: drops greeting and pending/failed turns
 * (with the user question they belong to), trims each turn and keeps the last
 * eight. The backend ``clean_history`` still re-validates roles and total size.
 */
export function buildHistory(messages: ChatMessage[]): Array<{ role: "user" | "assistant"; content: string }> {
  const turns: Array<{ role: "user" | "assistant"; content: string }> = [];
  for (const message of messages) {
    if (message.greeting) continue;
    if (message.role === "user") {
      const text = message.text.trim();
      if (text) turns.push({ role: "user", content: text.slice(0, HISTORY_CONTENT_LIMIT) });
      continue;
    }
    if (message.pending || message.error) {
      if (turns.length && turns[turns.length - 1].role === "user") turns.pop();
      continue;
    }
    const text = message.text.trim();
    if (text) turns.push({ role: "assistant", content: text.slice(0, HISTORY_CONTENT_LIMIT) });
  }
  return turns.slice(-HISTORY_TURN_LIMIT);
}
