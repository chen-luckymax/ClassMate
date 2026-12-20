import { useEffect, useRef } from "react";
import { FOCUS_TEXT_MIN, readSelectionText } from "../services/focusPick";
import type { ClassroomNote, ClassroomSection } from "../services/noteModel";
import { NoteMarkdown } from "./NoteMarkdown";

interface ClassroomPaperProps {
  runId: string | null;
  classroomNote: ClassroomNote;
  activeSection: ClassroomSection | null;
  loading: boolean;
  loadError: { message: string; detail: string } | null;
  onRetry: () => void;
  onPickFocus: (text: string) => void;
  onHelpTerm: (term: string, anchor?: HTMLElement) => void;
}

export function ClassroomPaper({
  runId,
  classroomNote,
  activeSection,
  loading,
  loadError,
  onRetry,
  onPickFocus,
  onHelpTerm,
}: ClassroomPaperProps) {
  const paperRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    paperRef.current?.scrollIntoView({ block: "start" });
    window.scrollTo({ top: 0 });
  }, [activeSection?.id]);

  const sectionMarkdown = activeSection?.markdown?.trim() ? activeSection.markdown : "";
  const markdown = sectionMarkdown || classroomNote.markdown;

  const handleMouseUp = () => {
    const selection = window.getSelection();
    const text = readSelectionText(selection, paperRef.current);
    if (text.length >= FOCUS_TEXT_MIN) {
      onPickFocus(text);
      selection?.removeAllRanges();
    }
  };

  return (
    <section className="paper" aria-label="笔记正文">
      {loading ? (
        <div className="paper-inner">
          <div className="eyebrow">正在打开这一节的笔记…</div>
          <div className="skeleton" style={{ height: 34, width: "58%", margin: "18px 0 14px" }} />
          <div className="skeleton" style={{ height: 16, width: "38%", marginBottom: 30 }} />
          <div className="skeleton" style={{ height: 14, marginBottom: 10 }} />
          <div className="skeleton" style={{ height: 14, marginBottom: 10 }} />
          <div className="skeleton" style={{ height: 14, width: "82%" }} />
        </div>
      ) : loadError ? (
        <div className="paper-inner">
          <section className="error-panel" role="alert">
            <div className="eyebrow">沉浸课堂</div>
            <h2>这篇笔记没能打开</h2>
            <p>{loadError.message}</p>
            <div className="error-detail">{loadError.detail || "请确认这一节的笔记已经生成。"}</div>
            <button className="btn btn-primary" type="button" onClick={onRetry}>
              再试一次
            </button>
          </section>
        </div>
      ) : (
        <div className="paper-inner">
          <div className="paper-head">
            <div>
              <div className="eyebrow">{classroomNote.course}</div>
              <h1>{classroomNote.displayTitle}</h1>
            </div>
          </div>
          {markdown.trim() ? (
            <div ref={paperRef} onMouseUp={handleMouseUp} className="note-focusable">
              <NoteMarkdown
                markdown={markdown}
                runId={runId}
                glossary={classroomNote.glossary}
                onHelpTerm={onHelpTerm}
              />
            </div>
          ) : (
            <p className="rail-empty">这一节的 Markdown 是空的，可以先用右侧小页问问讲了什么。</p>
          )}
        </div>
      )}
    </section>
  );
}
