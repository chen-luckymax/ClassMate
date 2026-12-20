import type { GlossaryTerm } from "../../services/noteModel";
import { renderInline, splitTableRow } from "./NoteInline";

interface BlockContext {
  glossary?: GlossaryTerm[];
  onHelpTerm?: (term: string) => void;
}

export function NoteTable({
  header,
  rows,
  glossary = [],
  onHelpTerm,
}: { header: string[]; rows: string[][] } & BlockContext) {
  return (
    <div className="note-table-wrap">
      <table>
        <thead>
          <tr>{header.map((cell, i) => <th key={i}>{renderInline(cell, glossary, onHelpTerm)}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, r) => (
            <tr key={r}>{header.map((_, c) => <td key={c}>{renderInline(row[c] ?? "", glossary, onHelpTerm)}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function NoteTableFromLines({ lines, glossary, onHelpTerm }: { lines: string[] } & BlockContext) {
  const [headerLine, ...body] = lines;
  return (
    <NoteTable
      header={splitTableRow(headerLine ?? "")}
      rows={body.map(splitTableRow)}
      glossary={glossary}
      onHelpTerm={onHelpTerm}
    />
  );
}

export function NoteQuote({ quotes, glossary, onHelpTerm }: { quotes: string[] } & BlockContext) {
  return (
    <blockquote>
      {quotes.map((quote, i) => <p key={i}>{renderInline(quote, glossary, onHelpTerm)}</p>)}
    </blockquote>
  );
}

export function NoteList({ ordered, items, glossary, onHelpTerm }: { ordered: boolean; items: string[] } & BlockContext) {
  const children = items.map((item, i) => <li key={i}>{renderInline(item, glossary, onHelpTerm)}</li>);
  return ordered ? <ol>{children}</ol> : <ul>{children}</ul>;
}
