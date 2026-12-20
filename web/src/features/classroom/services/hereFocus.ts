import type { NoteCue } from "../../../shared/api/client";
import type { ClassroomSection } from "./noteModel";

/** Cap the excerpt bound to the current section for the "这里不懂" action. */
const HERE_FOCUS_LIMIT = 300;
/** Cues within this many seconds of the playhead count as the current fragment. */
const NEARBY_CUE_WINDOW = 15;

export interface HereFocus {
  focus: string;
  concept: string;
}

/**
 * Bind the question to the current section: cues inside the section (or within
 * ±15s of the playhead when there is no timed range) become the focus excerpt;
 * the section title backs the concept instead of stacking unrelated concepts.
 */
export function buildHereFocus(
  section: ClassroomSection | null,
  cues: NoteCue[],
  playhead: number | null,
  currentConcept: string,
): HereFocus {
  const inSection = section?.timed
    ? cues.filter((cue) => cue.start >= section.start && cue.end <= section.end)
    : cues.filter((cue) => playhead != null && Math.abs(cue.start - playhead) <= NEARBY_CUE_WINDOW);
  let focus = inSection.map((cue) => cue.text).join(" ").replace(/\s+/g, " ").trim();
  if (!focus) {
    focus = (section?.summary || section?.markdown || "").replace(/\s+/g, " ").trim();
  }
  focus = focus.slice(0, HERE_FOCUS_LIMIT);
  const fallbackConcept = (section?.title || "").trim();
  return { focus, concept: currentConcept.trim() || fallbackConcept };
}
