import { useEffect, useRef, useState } from "react";
import { Image, Pencil, Type, X } from "lucide-react";
import { SOURCE_KIND_OPTIONS, type SourceKindId } from "../services/focusPick";
import { excerptPreview, type Excerpt } from "../services/multiFocus";
import { FocusEditBar } from "./FocusEditBar";
import { FocusExcerptList } from "./FocusExcerptList";

interface FocusPickRowProps {
  focusText: string;
  sourceId: SourceKindId;
  disabled: boolean;
  picking: boolean;
  excerpts: Excerpt[];
  onClearFocus: () => void;
  onRemoveExcerpt: (id: string) => void;
  onClearExcerpts: () => void;
  onPickScreen: () => void;
  onPickText: () => void;
  onSaveFocus: (text: string) => void;
}

export function FocusPickRow({
  focusText, sourceId, disabled, picking, excerpts,
  onClearFocus, onRemoveExcerpt, onClearExcerpts,
  onPickScreen, onPickText, onSaveFocus,
}: FocusPickRowProps) {
  const [editing, setEditing] = useState(false);
  const [listOpen, setListOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const activeSource = SOURCE_KIND_OPTIONS.find((option) => option.id === sourceId);
  const hasExcerpts = excerpts.length > 0;

  useEffect(() => {
    if (!listOpen) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) setListOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") setListOpen(false);
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [listOpen]);

  if (editing) {
    return (
      <div className="focus-row">
        <FocusEditBar
          initialText={focusText}
          disabled={disabled}
          onSave={(text) => { onSaveFocus(text); setEditing(false); }}
          onCancel={() => setEditing(false)}
        />
      </div>
    );
  }

  if (!hasExcerpts && !focusText) {
    return (
      <div className="focus-row">
        <button type="button" className="quick-btn capture-entry" onClick={onPickScreen} disabled={disabled}>
          <Image size={13} aria-hidden="true" />
          截图
        </button>
        <button
          type="button"
          className={`quick-btn capture-entry${picking ? " active" : ""}`}
          aria-pressed={picking}
          onClick={onPickText}
          disabled={disabled}
        >
          <Type size={13} aria-hidden="true" />
          划词
        </button>
      </div>
    );
  }

  const preview = hasExcerpts ? excerptPreview(excerpts) : focusText.slice(0, 60);
  const handleClearAll = () => { onClearFocus(); onClearExcerpts(); setListOpen(false); };

  return (
    <div className="focus-row" ref={rootRef}>
      <div className="focus-chip" aria-label="当前所指内容">
        <span className="focus-badge">{activeSource?.label ?? "来源"}</span>
        <span className="focus-chip-text" title={preview}>{preview}</span>
        {hasExcerpts && excerpts.length > 1 ? (
          <button
            type="button"
            className="focus-more"
            aria-label={`查看全部 ${excerpts.length} 条摘录`}
            onClick={() => setListOpen((value) => !value)}
          >
            +{excerpts.length - 1}
          </button>
        ) : null}
        {!hasExcerpts ? (
          <button type="button" className="focus-edit" aria-label="修改所指内容" onClick={() => setEditing(true)} disabled={disabled}>
            <Pencil size={11} aria-hidden="true" />
          </button>
        ) : null}
        <button type="button" className="focus-clear" aria-label="清除所指内容" onClick={handleClearAll}>
          <X size={11} aria-hidden="true" />
        </button>
      </div>
      <div className="focus-tools">
        <button type="button" className="quick-btn" onClick={onPickScreen} disabled={disabled}>换图</button>
        <button
          type="button"
          className={`quick-btn${picking ? " active" : ""}`}
          aria-pressed={picking}
          onClick={onPickText}
          disabled={disabled}
        >
          划词
        </button>
      </div>
      {listOpen && hasExcerpts ? (
        <FocusExcerptList excerpts={excerpts} onRemove={onRemoveExcerpt} onClearAll={handleClearAll} />
      ) : null}
    </div>
  );
}
