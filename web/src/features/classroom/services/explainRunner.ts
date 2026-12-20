import { streamExplanation } from "../../../shared/api/client";
import {
  applyAnchor,
  applyDelta,
  applyFailure,
  applyResult,
  applyStart,
  applyStatus,
  applyStopped,
  type ChatMessage,
  type FocusContext,
} from "./chat";

export interface ExplainRunInput {
  question: string;
  runId: string;
  playhead: number | null;
  concept: string;
  focusText: string;
  level: string;
  strategy: string;
  sourceKind: string;
  focusContext: FocusContext | null;
  image?: string;
  history: Array<{ role: "user" | "assistant"; content: string }>;
}

type UpdateMessages = (updater: (prev: ChatMessage[]) => ChatMessage[]) => void;

/** Stream one explanation into the message list, mapping abort/error states. */
export async function runExplanation(
  input: ExplainRunInput,
  setMessages: UpdateMessages,
  petId: number,
  controller: AbortController,
): Promise<void> {
  try {
    const result = await streamExplanation(
      {
        question: input.question,
        media_id: input.runId,
        playhead: input.playhead ?? undefined,
        concept: input.concept,
        top_k: 3,
        focus_text: input.focusText,
        focus_context: input.focusContext
          ? {
              section_id: input.focusContext.sectionId,
              section_title: input.focusContext.sectionTitle,
              section_start: input.focusContext.sectionStart,
              section_end: input.focusContext.sectionEnd,
            }
          : null,
        level: input.level,
        strategy: input.strategy,
        source_kind: input.sourceKind,
        history: input.history,
        image: input.image ?? "",
        use_model: true,
      },
      {
        onStatus: (status) => setMessages((prev) => applyStatus(prev, petId, status)),
        onStart: (start) => setMessages((prev) => applyStart(prev, petId, start)),
        onAnchor: (anchor) => setMessages((prev) => applyAnchor(prev, petId, anchor)),
        onDelta: (text) => setMessages((prev) => applyDelta(prev, petId, text)),
      },
      controller.signal,
    );
    setMessages((prev) => applyResult(prev, petId, result));
  } catch (err) {
    if (controller.signal.aborted) {
      setMessages((prev) => applyStopped(prev, petId));
      return;
    }
    const message = err instanceof Error ? err.message : "讲解生成失败，请稍后再试。";
    setMessages((prev) => applyFailure(prev, petId, message));
  }
}
