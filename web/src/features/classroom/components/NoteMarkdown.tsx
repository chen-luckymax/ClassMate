import type { ReactNode } from "react";
import type { GlossaryTerm } from "../services/noteModel";
import { NoteList, NoteQuote, NoteTableFromLines } from "./note-markdown/NoteBlocks";
import { NoteCodeBlock } from "./note-markdown/NoteCode";
import { NoteImage } from "./note-markdown/NoteImage";
import { renderInline } from "./note-markdown/NoteInline";

const HEADING_RE = /^(#{1,4})\s+(.*)$/;
const UL_RE = /^\s*[-*]\s+/;
const OL_RE = /^\s*\d+[.)]\s+/;
const QUOTE_RE = /^\s*>\s?/;
const HR_RE = /^\s*([-*_])\1{2,}\s*$/;
const IMAGE_RE = /^!\[(.*?)\]\(([^)\n]+)\)\s*$/;
const RESULT_LABEL_RE = /^(运行结果|改后运行结果)\s*[:：]\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}/;

function isBlockStart(lines: string[], i: number): boolean {
  const line = lines[i];
  if (!line || !line.trim()) return true;
  const trimmed = line.trim();
  return (
    trimmed.startsWith("```") ||
    HEADING_RE.test(line) ||
    UL_RE.test(line) ||
    OL_RE.test(line) ||
    QUOTE_RE.test(line) ||
    IMAGE_RE.test(trimmed) ||
    HR_RE.test(line) ||
    (line.includes("|") && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1]))
  );
}

interface NoteMarkdownProps {
  markdown: string;
  runId?: string | null;
  glossary?: GlossaryTerm[];
  onHelpTerm?: (term: string, anchor?: HTMLElement) => void;
}

/** Safe Markdown renderer for note.md: code, figures, tables, quotes and links. */
export function NoteMarkdown({ markdown, runId, glossary = [], onHelpTerm }: NoteMarkdownProps) {
  const lines = markdown.replace(/\r\n?/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let index = 0;
  let key = 0;

  while (index < lines.length) {
    const line = lines[index];
    const trimmed = line.trim();
    if (!trimmed) {
      index += 1;
      continue;
    }
    if (trimmed.startsWith("```")) {
      const lang = trimmed.slice(3).trim();
      const code: string[] = [];
      index += 1;
      while (index < lines.length && !lines[index].trim().startsWith("```")) {
        code.push(lines[index]);
        index += 1;
      }
      index += 1;
      blocks.push(<NoteCodeBlock key={key++} lang={lang} code={code} />);
      continue;
    }
    const heading = line.match(HEADING_RE);
    if (heading) {
      const level = Math.min(4, heading[1].length);
      const content = renderInline(heading[2], glossary, onHelpTerm);
      if (level === 1) blocks.push(<h1 key={key++}>{content}</h1>);
      else if (level === 2) blocks.push(<h2 key={key++}>{content}</h2>);
      else if (level === 3) blocks.push(<h3 key={key++}>{content}</h3>);
      else blocks.push(<h4 key={key++}>{content}</h4>);
      index += 1;
      continue;
    }
    if (HR_RE.test(line)) {
      blocks.push(<hr key={key++} />);
      index += 1;
      continue;
    }
    const image = trimmed.match(IMAGE_RE);
    if (image) {
      blocks.push(<NoteImage key={key++} src={image[2]} alt={image[1]} runId={runId} />);
      index += 1;
      continue;
    }
    if (RESULT_LABEL_RE.test(trimmed)) {
      blocks.push(<div className="note-result-label" key={key++}>{trimmed}</div>);
      index += 1;
      continue;
    }
    if (line.includes("|") && index + 1 < lines.length && TABLE_SEP_RE.test(lines[index + 1])) {
      const tableLines = [line];
      index += 2;
      while (index < lines.length && lines[index].includes("|") && lines[index].trim()) {
        tableLines.push(lines[index]);
        index += 1;
      }
      blocks.push(<NoteTableFromLines key={key++} lines={tableLines} glossary={glossary} onHelpTerm={onHelpTerm} />);
      continue;
    }
    if (QUOTE_RE.test(line)) {
      const quotes: string[] = [];
      while (index < lines.length && QUOTE_RE.test(lines[index])) {
        quotes.push(lines[index].replace(QUOTE_RE, ""));
        index += 1;
      }
      blocks.push(<NoteQuote key={key++} quotes={quotes} glossary={glossary} onHelpTerm={onHelpTerm} />);
      continue;
    }
    if (UL_RE.test(line) || OL_RE.test(line)) {
      const ordered = OL_RE.test(line);
      const marker = ordered ? OL_RE : UL_RE;
      const items: string[] = [];
      while (index < lines.length && marker.test(lines[index])) {
        items.push(lines[index].replace(marker, ""));
        index += 1;
      }
      blocks.push(<NoteList key={key++} ordered={ordered} items={items} glossary={glossary} onHelpTerm={onHelpTerm} />);
      continue;
    }
    const paragraph: string[] = [];
    while (index < lines.length && !isBlockStart(lines, index)) {
      paragraph.push(lines[index]);
      index += 1;
    }
    blocks.push(<p key={key++}>{renderInline(paragraph.join(" "), glossary, onHelpTerm)}</p>);
  }

  return <div className="note-markdown">{blocks}</div>;
}