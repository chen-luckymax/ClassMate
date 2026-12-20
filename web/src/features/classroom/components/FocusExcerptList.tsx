import { X } from "lucide-react";
import type { Excerpt } from "../services/multiFocus";

interface FocusExcerptListProps {
  excerpts: Excerpt[];
  onRemove: (id: string) => void;
  onClearAll: () => void;
}

/** Popover listing every circled excerpt: single delete or clear-all. */
export function FocusExcerptList({ excerpts, onRemove, onClearAll }: FocusExcerptListProps) {
  return (
    <div className="focus-menu" role="list">
      {excerpts.map((item, index) => (
        <div className="focus-menu-item" key={item.id} role="listitem">
          <span className="focus-menu-text" title={item.text}>
            【划词{index + 1}】{item.text}
          </span>
          <button
            type="button"
            className="focus-menu-remove"
            aria-label="删除这条摘录"
            onClick={() => onRemove(item.id)}
          >
            <X size={11} aria-hidden="true" />
          </button>
        </div>
      ))}
      <div className="focus-menu-divider" />
      <button type="button" className="focus-menu-item focus-menu-clear" onClick={onClearAll}>
        清空重选
      </button>
    </div>
  );
}
