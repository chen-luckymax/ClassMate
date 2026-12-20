/** Multi-select excerpts for the classroom companion.
 *
 * A single question can circle several snippets from the note or chat answer.
 * The excerpts are kept in order, capped at five, and merged into the request
 * ``focus_text`` as numbered blocks. This module is pure: no React, no fetch.
 */

export interface Excerpt {
  id: string;
  text: string;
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
export function addExcerpt(list: Excerpt[], raw: string): Excerpt[] {
  const text = normalizeExcerpt(raw);
  if (!text) return list;
  if (list.some((item) => item.text === text)) return list;
  const next = [...list, { id: nextId(), text }];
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

/**
 * Merge excerpts into the request ``focus_text``:
 *
 * ```
 * 【划词1】第一段内容
 * 【划词2】第二段内容
 * ```
 *
 * The whole block never exceeds :data:`FOCUS_TEXT_TOTAL_LIMIT`; when the
 * combined text is too long, later excerpts are trimmed first.
 */
export function mergeFocusText(excerpts: Excerpt[]): string {
  if (!excerpts.length) return "";
  const blocks = excerpts.map((item, index) => `【划词${index + 1}】${item.text}`);
  let merged = blocks.join("\n");
  if (merged.length <= FOCUS_TEXT_TOTAL_LIMIT) return merged;

  // Walk from the last excerpt back, trimming its overflow off the end until
  // the total fits; earlier excerpts keep their full snippet.
  const trimmed = [...blocks];
  for (let i = trimmed.length - 1; i >= 0; i -= 1) {
    merged = trimmed.join("\n");
    if (merged.length <= FOCUS_TEXT_TOTAL_LIMIT) break;
    const overflow = merged.length - FOCUS_TEXT_TOTAL_LIMIT;
    trimmed[i] = trimmed[i].slice(0, Math.max(0, trimmed[i].length - overflow - 1));
  }
  return trimmed.join("\n").slice(0, FOCUS_TEXT_TOTAL_LIMIT);
}

/** Short preview for the focus chip: first excerpt, ellipsis when longer. */
export function excerptPreview(excerpts: Excerpt[], limit = 60): string {
  const first = excerpts[0]?.text ?? "";
  return first.length > limit ? `${first.slice(0, limit)}…` : first;
}
