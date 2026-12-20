import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { excerptLabel, type Excerpt } from "../services/multiFocus";

interface FocusExcerptListProps {
  excerpts: Excerpt[];
  anchorRef: RefObject<HTMLButtonElement | null>;
  onRemove: (id: string) => void;
  onClearAll: () => void;
  onClose: () => void;
}

const POPOVER_GAP = 8;
const VIEWPORT_PADDING = 12;
const MAX_HEIGHT = 320;
const MIN_WIDTH = 150;
const MAX_WIDTH = 320;

/**
 * Popover listing every circled/screenshot focus item: single delete or
 * clear-all. Rendered through a portal to ``body`` with ``position: fixed`` so
 * it is never clipped by the chat log or companion card. It flips above the
 * trigger when there is no room below, clamps inside the viewport, and closes
 * on outside click, Escape, scroll or resize.
 */
export function FocusExcerptList({ excerpts, anchorRef, onRemove, onClearAll, onClose }: FocusExcerptListProps) {
  const popRef = useRef<HTMLDivElement | null>(null);
  const [style, setStyle] = useState<CSSProperties>({ opacity: 0 });

  useLayoutEffect(() => {
    const pop = popRef.current;
    const anchor = anchorRef.current;
    if (!pop || !anchor) return;
    const rect = anchor.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom - POPOVER_GAP;
    const spaceAbove = rect.top - POPOVER_GAP;
    const below = spaceBelow >= popRect.height || spaceAbove > spaceBelow;

    const top = below
      ? rect.bottom + POPOVER_GAP
      : Math.max(VIEWPORT_PADDING, rect.top - POPOVER_GAP - popRect.height);
    const width = Math.min(
      MAX_WIDTH,
      Math.max(MIN_WIDTH, Math.min(rect.width, window.innerWidth - VIEWPORT_PADDING * 2)),
    );
    const left = Math.max(
      VIEWPORT_PADDING,
      Math.min(rect.left, window.innerWidth - width - VIEWPORT_PADDING),
    );
    const maxHeight = Math.min(
      MAX_HEIGHT,
      below ? Math.max(80, spaceBelow) : Math.max(80, spaceAbove),
    );
    setStyle({ top, left, width, maxHeight, opacity: 1 });
  }, [anchorRef, excerpts.length]);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      const target = event.target as Node;
      if (popRef.current && !popRef.current.contains(target)) {
        // Clicks on the +N trigger are handled by the trigger's own toggle;
        // closing here too would make mousedown(false) + click(!false) reopen it.
        if (anchorRef.current && anchorRef.current.contains(target)) return;
        onClose();
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    const onViewportShift = () => onClose();
    const onScroll = (event: Event) => {
      // Scrolling inside the popover itself must not dismiss it; only an
      // outer scroll (chat log, page) detaches the popover from its trigger.
      if (popRef.current && event.target instanceof Node && popRef.current.contains(event.target)) return;
      onClose();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    window.addEventListener("resize", onViewportShift);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKey);
      window.removeEventListener("resize", onViewportShift);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [onClose]);

  return createPortal(
    <div ref={popRef} className="focus-menu" role="list" style={style}>
      <div className="focus-menu-list">
        {excerpts.map((item, index) => (
          <div className="focus-menu-item" key={item.id} role="listitem">
            <span className="focus-menu-text" title={item.text}>
              {excerptLabel(item, index)}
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
      </div>
      <div className="focus-menu-divider" />
      <button type="button" className="focus-menu-item focus-menu-clear" onClick={onClearAll}>
        清空重选
      </button>
    </div>,
    document.body,
  );
}
