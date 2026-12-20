import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { createPortal } from "react-dom";

interface TermHelpPopoverProps {
  term: string;
  explanation: string;
  anchor: HTMLElement;
  onClose: () => void;
}

const POPOVER_GAP = 8;
const VIEWPORT_PADDING = 12;
const MAX_WIDTH = 280;

/**
 * Notes often define a term as "`struct` 定义了…"; the popover already shows
 * the term as its heading, so drop a duplicated leading term and punctuation
 * instead of rendering "struct" followed by "struct 定义了…".
 */
function stripLeadingTerm(term: string, explanation: string): string {
  const text = explanation.trim();
  if (!term || !text) return text;
  const escaped = term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const prefix = new RegExp(
    `^[\\s\`*"'“”‘’「」]*${escaped}[\\s\`*"'“”‘’「」]*[:：,，、\\-—–]?\\s*`,
    "i",
  );
  const stripped = text.replace(prefix, "").trim();
  return stripped || text;
}

/**
 * Shared glossary explanation popover. It portals to ``body`` with fixed
 * positioning, flips above the trigger when there is no room below, clamps
 * horizontally inside the viewport, and closes on outside click or Escape.
 */
export function TermHelpPopover({ term, explanation, anchor, onClose }: TermHelpPopoverProps) {
  const popRef = useRef<HTMLDivElement | null>(null);
  const [style, setStyle] = useState<CSSProperties>({ opacity: 0 });

  useLayoutEffect(() => {
    const pop = popRef.current;
    if (!pop) return;
    const rect = anchor.getBoundingClientRect();
    const popRect = pop.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom - POPOVER_GAP;
    const below = spaceBelow >= popRect.height || rect.top > spaceBelow;
    const top = below ? rect.bottom + POPOVER_GAP : rect.top - POPOVER_GAP - popRect.height;
    const left = Math.max(
      VIEWPORT_PADDING,
      Math.min(rect.left, window.innerWidth - MAX_WIDTH - VIEWPORT_PADDING),
    );
    const clampedTop = Math.max(
      VIEWPORT_PADDING,
      Math.min(top, window.innerHeight - popRect.height - VIEWPORT_PADDING),
    );
    setStyle({ top: clampedTop, left, maxWidth: MAX_WIDTH, opacity: 1 });
  }, [anchor]);

  useEffect(() => {
    const onPointerDown = (event: MouseEvent) => {
      if (popRef.current && !popRef.current.contains(event.target as Node)) onClose();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  return createPortal(
    <div ref={popRef} className="term-help-popover" role="tooltip" style={style}>
      <b>{term}</b>
      <span>{stripLeadingTerm(term, explanation) || "这是你之前问过的术语，暂未补充解释。"}</span>
    </div>,
    document.body,
  );
}
