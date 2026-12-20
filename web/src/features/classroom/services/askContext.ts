import type { ChatMessage, FocusContext } from "./chat";
import { mergeFocusText, type Excerpt } from "./multiFocus";
import { sectionContext } from "./sectionContext";
import type { ClassroomSection } from "./noteModel";

export interface AskContext {
  focusText: string;
  focusContext: FocusContext | null;
  playhead: number | null;
  concept: string;
  term: string;
  excerpts: string[];
}

interface AskInput {
  focusText: string;
  excerpts: Excerpt[];
  concept: string;
  playhead: number | null;
  activeSection: ClassroomSection | null;
  term?: string;
}

/**
 * Resolve the anchor context for a question. A follow-up reuses the original
 * question's excerpts, focus text, playhead and section binding; a fresh
 * question builds those from the current session state.
 */
export function resolveAskContext(anchor: ChatMessage | null, input: AskInput): AskContext {
  if (anchor) {
    return {
      focusText: anchor.focusText ?? "",
      focusContext: anchor.focusContext ?? null,
      playhead: anchor.playhead ?? input.playhead,
      concept: (anchor.concept ?? input.concept).trim(),
      term: anchor.term ?? input.term ?? "",
      excerpts: anchor.excerpts ?? [],
    };
  }
  const excerpts = input.excerpts.map((item) => item.text);
  return {
    focusText: excerpts.length ? mergeFocusText(input.excerpts) : input.focusText,
    focusContext: sectionContext(input.activeSection),
    playhead: input.playhead,
    concept: input.concept.trim(),
    term: input.term ?? "",
    excerpts,
  };
}
