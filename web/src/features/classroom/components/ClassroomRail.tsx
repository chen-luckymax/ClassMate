import { ArrowLeft } from "lucide-react";
import { formatSeconds } from "../../../shared/lib/format";
import type { ClassroomNote, ClassroomSection, ConceptEntry } from "../services/noteModel";
import { GlossaryChip } from "./GlossaryChip";

interface ClassroomRailProps {
  classroomNote: ClassroomNote;
  sections: ClassroomSection[];
  activeSectionId: string;
  conceptEntries: ConceptEntry[];
  onBack: () => void;
  onSelectSection: (section: ClassroomSection) => void;
  onAskTerm: (term: string) => void;
  onHelpTerm: (term: string, anchor: HTMLElement) => void;
}

function sectionRange(section: ClassroomSection): string {
  if (!section.timed || section.end <= section.start) return "";
  return `${formatSeconds(section.start)}–${formatSeconds(section.end)}`;
}

export function ClassroomRail({
  classroomNote,
  sections,
  activeSectionId,
  conceptEntries,
  onBack,
  onSelectSection,
  onAskTerm,
  onHelpTerm,
}: ClassroomRailProps) {
  return (
    <aside className="study-rail" aria-label="课程与章节">
      <div className="rail-head-card">
        <span className="stamp">正在学</span>
        <button className="rail-back" type="button" onClick={onBack}>
          <ArrowLeft size={15} aria-hidden="true" />
          返回今日学习台
        </button>
        <p className="rail-course">{classroomNote.course}</p>
        <h1>{classroomNote.displayTitle}</h1>
      </div>
      <div className="rail-section">
        <div className="rail-head">
          <b>本章目录</b>
          <span>{sections.length} 节</span>
        </div>
        {sections.length ? (
          <ol className="toc-list">
            {sections.map((section, index) => {
              const range = sectionRange(section);
              return (
                <li key={section.id}>
                  <button
                    type="button"
                    className={`toc-item${activeSectionId === section.id ? " current" : ""}`}
                    onClick={() => onSelectSection(section)}
                  >
                    <span className="num">{String(index + 1).padStart(2, "0")}</span>
                    <span className="toc-name">
                      <span className="name">{section.title || "未命名段落"}</span>
                      {range ? <span className="dur">{range}</span> : null}
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        ) : (
          <p className="rail-empty">这篇笔记没有分节，仍然可以直接问小页。</p>
        )}
      </div>
      {conceptEntries.length ? (
        <div className="rail-section">
          <div className="rail-head">
            <b>本节术语</b>
            <span>不懂的术语点 ? 看一句解释</span>
          </div>
          <div className="concept-chips">
            {conceptEntries.map((entry) => (
              <GlossaryChip
                key={entry.key}
                entry={entry}
                onAskTerm={onAskTerm}
                onHelpTerm={onHelpTerm}
              />
            ))}
          </div>
        </div>
      ) : null}
    </aside>
  );
}
