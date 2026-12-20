/** Multi-select focus items for the classroom companion.
 *
 * A single question can circle several snippets from the note, attach a
 * screenshot's recognized text, or keep a hand-edited focus line. Each item
 * keeps its source so the focus chip and popover can show where it came from
 * and remove it individually. Items are kept in order, capped at five, and
 * merged into the request ``focus_text`` as labeled blocks. This module is
 * pure: no React, no fetch.
 */

/** Where a focus item came from: circled text, screenshot OCR, or manual edit. */
export type FocusSourceKind = "excerpt" | "capture" | "manual";

export interface Excerpt {
  id: string;
  text: string;
  source: FocusSourceKind;
}

/** Hard cap on the number of circled excerpts per question. */
export const MAX_EXCERPTS = 5;

/** Total length bound for the merged ``focus_text`` sent to the tutor. */
export const FOCUS_TEXT_TOTAL_LIMIT = 1200;

/** Per-excerpt bound; long snippets are trimmed before merging. */
export const PER_EXCERPT_LIMIT = 240;

let excerptCounter = 0;

function nextId(): string {
  excerptCounter += 1;
  return `excerpt-${excerptCounter}`;
}

/** Collapse whitespace and trim one circled snippet to its per-item bound. */
export function normalizeExcerpt(raw: string | null | undefined): string {
  const text = (raw ?? "").replace(/\s+/g, " ").trim();
  return text.slice(0, PER_EXCERPT_LIMIT);
}

/** Append a snippet; duplicates are ignored. When the list is full the
 *  oldest excerpt drops off so the newest selection always stays visible. */
export function addExcerpt(list: Excerpt[], raw: string, source: FocusSourceKind = "excerpt"): Excerpt[] {
  const text = normalizeExcerpt(raw);
  if (!text) return list;
  if (list.some((item) => item.text === text)) return list;
  const next = [...list, { id: nextId(), text, source }];
  return next.length > MAX_EXCERPTS ? next.slice(next.length - MAX_EXCERPTS) : next;
}

/** Remove one excerpt by id; unknown ids leave the list untouched. */
export function removeExcerpt(list: Excerpt[], id: string): Excerpt[] {
  return list.filter((item) => item.id !== id);
}

/** Drop every excerpt (the "清空重选" action). */
export function clearExcerpts(): Excerpt[] {
  return [];
}

/** Human label for one item, with a source tag:
 *
 * ```
 * 【划词1】第一段内容
 * 【截图】画面里认出的文字
 * 【手打】手动改过的一句
 * ```
 */
export function excerptLabel(item: Excerpt, index: number): string {
  switch (item.source) {
    case "capture":
      return `【截图】${item.text}`;
    case "manual":
      return `【手打】${item.text}`;
    default:
      return `【划词${index + 1}】${item.text}`;
  }
}

/**
 * Merge focus items into the request ``focus_text``. Every source keeps its
 * labeled block so a screenshot and circled excerpts sent to the tutor never
 * overwrite each other. The whole block never exceeds
 * :data:`FOCUS_TEXT_TOTAL_LIMIT`; when the combined text is too long, later
 * items are trimmed first.
 */
export function mergeFocusText(items: Excerpt[]): string {
  if (!items.length) return "";
  const blocks = items.map((item, index) => excerptLabel(item, index));
  let merged = blocks.join("\n");
  if (merged.length <= FOCUS_TEXT_TOTAL_LIMIT) return merged;

  // Walk from the last item back, trimming its overflow off the end until the
  // total fits; earlier items keep their full snippet.
  const trimmed = [...blocks];
  for (let i = trimmed.length - 1; i >= 0; i -= 1) {
    merged = trimmed.join("\n");
    if (merged.length <= FOCUS_TEXT_TOTAL_LIMIT) break;
    const overflow = merged.length - FOCUS_TEXT_TOTAL_LIMIT;
    trimmed[i] = trimmed[i].slice(0, Math.max(0, trimmed[i].length - overflow - 1));
  }
  return trimmed.join("\n").slice(0, FOCUS_TEXT_TOTAL_LIMIT);
}

/** Short preview for the focus chip: first item, ellipsis when longer. */
export function excerptPreview(items: Excerpt[], limit = 60): string {
  const first = items[0]?.text ?? "";
  return first.length > limit ? `${first.slice(0, limit)}…` : first;
}
