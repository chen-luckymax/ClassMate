import type { ChatMessage } from "./chat";

export const HISTORY_TURN_LIMIT = 8;
export const HISTORY_CONTENT_LIMIT = 400;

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
