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
  // The manual focus line and every circled/screenshot item are kept as
  // separate labeled blocks; neither source overwrites the other when they
  // are merged into the request ``focus_text``.
  const manual = input.focusText.trim();
  const mergedItems = [
    ...(manual ? [{ id: "manual", text: manual, source: "manual" as const }] : []),
    ...input.excerpts,
  ];
  const excerpts = mergedItems.map((item) => item.text);
  return {
    focusText: mergeFocusText(mergedItems),
    focusContext: sectionContext(input.activeSection),
    playhead: input.playhead,
    concept: input.concept.trim(),
    term: input.term ?? "",
    excerpts,
  };
}
