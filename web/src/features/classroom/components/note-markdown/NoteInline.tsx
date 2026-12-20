import { Fragment, type ReactNode } from "react";
import type { GlossaryTerm } from "../../services/noteModel";

const INLINE_RE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\n]+\))/g;

function renderPlain(text: string, glossary: GlossaryTerm[], onHelpTerm?: (term: string, anchor?: HTMLElement) => void): ReactNode[] {
  if (!glossary.length || !onHelpTerm) return [text];
  const terms = [...glossary].sort((a, b) => b.term.length - a.term.length);
  const nodes: ReactNode[] = [];
  let rest = text;
  let key = 0;
  while (rest) {
    const hit = terms.find((term) => rest.includes(term.term));
    if (!hit) {
      nodes.push(rest);
      break;
    }
    const idx = rest.indexOf(hit.term);
    if (idx > 0) nodes.push(rest.slice(0, idx));
    nodes.push(
      <span className="glossary-term" key={key++}>
        {hit.term}
        <button
          type="button"
          className="glossary-help"
          aria-label={`解释 ${hit.term}`}
          onClick={(event) => onHelpTerm(hit.term, event.currentTarget)}
        >
          ?
        </button>
      </span>,
    );
    rest = rest.slice(idx + hit.term.length);
  }
  return nodes;
}

export function renderInline(
  text: string,
  glossary: GlossaryTerm[] = [],
  onHelpTerm?: (term: string, anchor?: HTMLElement) => void,
): ReactNode[] {
  const parts = text.split(INLINE_RE);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={index}>{part.slice(1, -1)}</code>;
    }
    const link = part.match(/^\[([^\]]+)\]\(([^)\n]+)\)$/);
    if (link) {
      const href = link[2].trim();
      if (/^(https?:\/\/|\/)/i.test(href)) {
        return (
          <a key={index} href={href} target={href.startsWith("http") ? "_blank" : undefined} rel="noreferrer">
            {link[1]}
          </a>
        );
      }
      return <Fragment key={index}>{link[1]}</Fragment>;
    }
    return <Fragment key={index}>{renderPlain(part, glossary, onHelpTerm)}</Fragment>;
  });
}

export function splitTableRow(line: string): string[] {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
}
