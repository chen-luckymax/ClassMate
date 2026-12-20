/** Focus-text selection and source-kind mapping for the classroom paper. */

export const FOCUS_TEXT_LIMIT = 800;
export const FOCUS_TEXT_MIN = 2;

/** Source-kind options: backend accepts video/code/text/screen; note/subtitle both map to text. */
export const SOURCE_KIND_OPTIONS = [
  { id: "video", kind: "video", label: "视频" },
  { id: "subtitle", kind: "text", label: "字幕" },
  { id: "note", kind: "text", label: "笔记" },
  { id: "screen", kind: "screen", label: "画面" },
] as const;

export type SourceKindId = (typeof SOURCE_KIND_OPTIONS)[number]["id"];

export const DEFAULT_SOURCE_ID: SourceKindId = "video";

export function sourceKindFor(id: SourceKindId): string {
  return SOURCE_KIND_OPTIONS.find((option) => option.id === id)?.kind ?? "video";
}

/** Collapse whitespace, trim and cap a picked excerpt to the focus-text bound. */
export function normalizeFocusText(raw: string | null | undefined): string {
  const text = (raw ?? "").replace(/\s+/g, " ").trim();
  return text.slice(0, FOCUS_TEXT_LIMIT);
}

/**
 * Read the current DOM selection when it lives inside the paper root.
 * Returns "" for collapsed/empty selections or selections outside the root.
 */
export function readSelectionText(selection: Selection | null, root: HTMLElement | null): string {
  if (!selection || !root || selection.isCollapsed) return "";
  if (!root.contains(selection.anchorNode)) return "";
  return normalizeFocusText(selection.toString());
}
