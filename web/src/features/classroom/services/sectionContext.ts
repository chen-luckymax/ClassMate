import { formatSeconds } from "../../../shared/lib/format";
import type { FocusContext } from "./chat";
import type { ClassroomSection } from "./noteModel";

/**
 * Build the section binding attached to a question. Timed sections keep their
 * start/end; review-style untimed sections send null bounds so the tutor does
 * not match them against playhead 0.
 */
export function sectionContext(section: ClassroomSection | null): FocusContext | null {
  if (!section) return null;
  return {
    sectionId: section.id,
    sectionTitle: section.title,
    sectionStart: section.timed ? section.start : null,
    sectionEnd: section.timed ? section.end : null,
  };
}

/** Short "正在问：第 N 节 · 标题（起止）" label for the companion context row. */
export function sectionContextLabel(sections: ClassroomSection[], activeSection: ClassroomSection | null): string {
  if (!activeSection) return "正在问：本课内容";
  const index = sections.findIndex((section) => section.id === activeSection.id);
  const range =
    activeSection.timed && activeSection.end > activeSection.start
      ? `（${formatSeconds(activeSection.start)}–${formatSeconds(activeSection.end)}）`
      : "";
  return `正在问：第 ${index + 1} 节 · ${activeSection.title}${range}`;
}
