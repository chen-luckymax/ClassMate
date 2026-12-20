import type { ConceptEntry } from "../services/noteModel";

interface GlossaryChipProps {
  entry: ConceptEntry;
  onAskTerm: (term: string) => void;
  onHelpTerm: (term: string, anchor: HTMLElement) => void;
}

/**
 * A glossary chip: the name fills an "explain this term" question; the small
 * "?" opens the shared explanation popover. Mastery percentages and the hidden
 * concept-toggle state were removed in P6.3.
 */
export function GlossaryChip({ entry, onAskTerm, onHelpTerm }: GlossaryChipProps) {
  return (
    <span className="concept-chip">
      <button type="button" className="concept-name" onClick={() => onAskTerm(entry.name)}>
        {entry.name}
      </button>
      <button
        type="button"
        className="concept-help"
        aria-label={`解释 ${entry.name}`}
        onClick={(event) => onHelpTerm(entry.name, event.currentTarget)}
      >
        ?
      </button>
    </span>
  );
}
