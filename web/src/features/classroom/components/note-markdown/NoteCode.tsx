import { Fragment, type ReactNode } from "react";

const GO_KEYWORDS = new Set([
  "package", "import", "func", "type", "struct", "interface", "var", "const",
  "return", "if", "else", "for", "range", "switch", "case", "default", "break",
  "continue", "defer", "go", "chan", "select", "map", "nil", "true", "false", "iota",
]);
const GO_TYPES = new Set([
  "string", "int", "int8", "int16", "int32", "int64", "uint", "uint8", "uint16",
  "uint32", "uint64", "float32", "float64", "bool", "byte", "rune", "error", "any",
]);
const GO_FUNCTIONS = new Set([
  "len", "cap", "make", "new", "append", "copy", "delete", "panic", "recover",
  "print", "println", "close",
]);
const TOKEN_RE = /(\/\/.*$|"(?:\\.|[^"\\])*"|`[^`]*`|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

export function renderCodeLine(line: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let key = 0;
  TOKEN_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = TOKEN_RE.exec(line)) !== null) {
    if (match.index > last) out.push(<Fragment key={key++}>{line.slice(last, match.index)}</Fragment>);
    const token = match[0];
    const after = line.slice(match.index + token.length);
    let kind = "";
    if (token.startsWith("//")) kind = "comment";
    else if (/^["'`]/.test(token)) kind = "string";
    else if (/^\d/.test(token)) kind = "number";
    else if (GO_KEYWORDS.has(token)) kind = "keyword";
    else if (GO_TYPES.has(token) || /^[A-Z]/.test(token)) kind = "type";
    else if (GO_FUNCTIONS.has(token) || after.startsWith("(")) kind = "func";
    out.push(kind ? <span key={key++} className={`tok-${kind}`}>{token}</span> : <Fragment key={key++}>{token}</Fragment>);
    last = match.index + token.length;
  }
  if (last < line.length) out.push(<Fragment key={key++}>{line.slice(last)}</Fragment>);
  return out.length ? out : [<Fragment key="empty"> </Fragment>];
}

export function NoteCodeBlock({ lang, code }: { lang: string; code: string[] }) {
  return (
    <div className="note-code-wrap">
      <div className="note-code-bar">
        <span className="note-code-dots" aria-hidden="true"><i /><i /><i /></span>
        <span>{lang || "code"}</span>
      </div>
      <pre className="note-code">
        <code>
          {code.map((codeLine, i) => (
            <span className="note-code-line" key={i}>{renderCodeLine(codeLine)}</span>
          ))}
        </code>
      </pre>
    </div>
  );
}