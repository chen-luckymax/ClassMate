import type { Note, NoteSection } from "../../../shared/api/client";

/** Glossary term supplied by the backend note contract. */
export interface GlossaryTerm {
  term: string;
  explanation: string;
  mastery: number;
}

/** A cleaned note section; old/partial payloads fall back to safe defaults. */
export interface ClassroomSection {
  id: string;
  title: string;
  start: number;
  end: number;
  markdown: string;
  summary: string;
  timed: boolean;
}

/** Normalized view of a classroom note for the P6.2 UI. */
export interface ClassroomNote {
  course: string;
  displayTitle: string;
  sections: ClassroomSection[];
  glossary: GlossaryTerm[];
  markdown: string;
}

/** A concept entry shown in the left rail, sourced from glossary or fallback concepts. */
export interface ConceptEntry {
  key: string;
  name: string;
  explanation: string;
  mastery: number;
  source: "glossary" | "concept";
}

/**
 * Strip the course prefix and an optional `p17` / `p 17` episode prefix from a
 * raw note title, leaving the leaf name such as "17. 结构体tag".
 */
export function deriveLeafTitle(rawTitle: string, course: string): string {
  const cleaned = (rawTitle || "").trim();
  if (!cleaned) return "";
  let rest = cleaned;
  if (course && rest.startsWith(course)) rest = rest.slice(course.length).trim();
  rest = rest.replace(/^\s*p\s?\d{1,3}\s+/i, "").trim();
  return rest || cleaned;
}

function toSection(raw: NoteSection): ClassroomSection {
  const extra = raw as NoteSection & Partial<{ markdown: string; summary: string; timed: boolean }>;
  const start = Number(raw.start) || 0;
  const end = Number(raw.end) || 0;
  return {
    id: String(raw.id ?? ""),
    title: String(raw.title ?? ""),
    start,
    end,
    markdown: String(extra.markdown ?? ""),
    summary: String(extra.summary ?? ""),
    timed: extra.timed ?? end > start,
  };
}

/** Read the note with safe defaults for older payloads that miss the new fields. */
export function readClassroomNote(note: Note | null): ClassroomNote {
  if (!note) return { course: "", displayTitle: "", sections: [], glossary: [], markdown: "" };
  const extra = note as Note & Partial<{ display_title: string; glossary: GlossaryTerm[] }>;
  const course = String(note.course ?? "").trim();
  const displayTitle = String(extra.display_title ?? "").trim() || deriveLeafTitle(note.title, course);
  const sections = (note.sections ?? []).map(toSection);
  const glossary = (extra.glossary ?? [])
    .map((item) => ({
      term: String(item.term ?? "").trim(),
      explanation: String(item.explanation ?? "").trim(),
      mastery: Math.max(0, Math.min(1, Number(item.mastery ?? 0))),
    }))
    .filter((item) => item.term);
  return { course, displayTitle, sections, glossary, markdown: String(note.markdown ?? "") };
}

const BAD_CONCEPT_PATTERNS = [
  /改了会怎样/,
  /我们这一刻/,
  /这一刻/,
  /会怎样$/,
  /[？?]\s*$/,
  /^我这/,
  /好那么/,
];

/**
 * Fallback concept filter: drop long transcript sentences, spoken filler and
 * question-like raw captions before they can become chips.
 */
export function isCleanConcept(name: string): boolean {
  const text = name.trim();
  if (!text || text.length > 24) return false;
  const spaces = (text.match(/\s/g) ?? []).length;
  if (text.length > 4 && spaces / text.length > 0.3) return false;
  return !BAD_CONCEPT_PATTERNS.some((re) => re.test(text));
}
