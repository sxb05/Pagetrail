import { useEffect, useState, type ReactNode } from "react";
import { Check, ChevronDown, Copy, ExternalLink, FileCode2, AlertTriangle } from "lucide-react";
import "./EngineeringMessageRenderer.css";

export type EngineeringSource = {
  type?: string;
  label: string;
  url?: string | null;
  source_id?: string | null;
  commit_sha?: string | null;
  status?: string | null;
  error?: string | null;
};

export type EngineeringMessageMetadata = {
  workflow_type?: string;
  read_only?: boolean;
  run_id?: number;
  streaming?: boolean;
  policy_name?: string;
  preferred_model?: string;
  attempted_models?: string[];
  requested_model?: string;
  model_used?: string;
  model_display_name?: string;
  provider_used?: string;
  fallback_used?: boolean;
  attempt_count?: number;
  failure_category?: string | null;
  routing_duration_ms?: number;
  request_id?: string;
  sources?: EngineeringSource[];
};

export type AdaptiveLayoutMode =
  | "compact"
  | "code"
  | "report"
  | "debugging"
  | "code_review"
  | "ci_investigation"
  | "project_report";

export function detectAdaptiveLayout(
  content: string,
  metadata?: EngineeringMessageMetadata,
): AdaptiveLayoutMode {
  const wf = metadata?.workflow_type;
  if (wf === "code_review") return "code_review";
  if (wf === "ci_investigation") return "ci_investigation";
  if (wf === "issue_triage") return "report";

  const lower = content.toLowerCase();
  if (/\b(symptoms?|root cause|stack trace|reproduction)\b/.test(lower) && /^#{1,4}\s+/m.test(content)) {
    return "debugging";
  }
  if (/\b(executive summary|key risks|project report)\b/.test(lower) && /^#{1,4}\s+/m.test(content)) {
    return "project_report";
  }
  if (
    /^#{1,4}\s+(direct conclusion|what was actually retrieved|source references|technical explanation)/im.test(
      content,
    )
  ) {
    return "report";
  }
  const fenceCount = (content.match(/```/g) || []).length;
  if (fenceCount >= 2 && content.length < 2400 && !/^#{1,2}\s+/m.test(content)) {
    return "code";
  }
  return "compact";
}

function sanitizeSafeUrl(rawUrl?: string | null): { href: string; external: boolean } | null {
  if (!rawUrl) return null;
  if (rawUrl.startsWith("/projects/") || rawUrl.startsWith("/app")) {
    return { href: rawUrl, external: false };
  }
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return { href: parsed.toString(), external: true };
    }
  } catch {
    return null;
  }
  return null;
}

const FILE_CITATION_RE = /^([A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)+\.[A-Za-z0-9]{1,10})(?::(\d+)(?:-(\d+))?)?$/;

function resolveCitationLink(
  token: string,
  sources: EngineeringSource[],
): { href: string; external: boolean; label: string } | null {
  const match = token.match(FILE_CITATION_RE);
  if (!match) return null;
  const [, filePath, startLine, endLine] = match;

  const matchedSource = sources.find((src) => {
    const label = (src.label || "").trim();
    return label === filePath || label.endsWith(`/${filePath}`) || (src.url && src.url.includes(filePath));
  });
  if (!matchedSource || !matchedSource.url) return null;

  const safe = sanitizeSafeUrl(matchedSource.url);
  if (!safe) return null;

  let finalHref = safe.href;
  if (startLine && safe.external && finalHref.includes("github.com") && !finalHref.includes("#L")) {
    finalHref = endLine ? `${finalHref}#L${startLine}-L${endLine}` : `${finalHref}#L${startLine}`;
  }
  return { href: finalHref, external: safe.external, label: token };
}

const KEYWORD_SETS: Record<string, Set<string>> = {
  python: new Set([
    "def", "class", "return", "if", "elif", "else", "for", "while", "try", "except",
    "finally", "with", "as", "import", "from", "async", "await", "yield", "raise",
    "pass", "break", "continue", "in", "is", "not", "and", "or", "True", "False", "None",
  ]),
  js: new Set([
    "function", "const", "let", "var", "return", "if", "else", "for", "while", "try",
    "catch", "finally", "import", "export", "from", "default", "async", "await", "type",
    "interface", "extends", "implements", "new", "true", "false", "null", "undefined",
  ]),
  sql: new Set([
    "SELECT", "FROM", "WHERE", "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE",
    "CREATE", "TABLE", "INDEX", "ALTER", "JOIN", "LEFT", "INNER", "ON", "AND", "OR",
    "NOT", "NULL", "AS", "ORDER", "BY", "LIMIT", "GROUP", "HAVING",
  ]),
};

function normalizeLang(lang: string): string {
  const lower = lang.trim().toLowerCase();
  if (["py", "python", "python3"].includes(lower)) return "python";
  if (["ts", "tsx", "js", "jsx", "typescript", "javascript"].includes(lower)) return "js";
  if (["sql", "postgres", "postgresql"].includes(lower)) return "sql";
  return lower || "text";
}

function highlightLine(line: string, lang: string, lineKey: string): ReactNode {
  const norm = normalizeLang(lang);
  const keywords = KEYWORD_SETS[norm];
  if (!keywords) return line;

  const tokenRegex =
    norm === "python"
      ? /(#.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g
      : norm === "sql"
        ? /(--.*$|'(?:''|[^'])*'|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g
        : /(\/\/.*$|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b)/g;

  const parts: ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  let idx = 0;

  while ((match = tokenRegex.exec(line)) !== null) {
    if (match.index > last) {
      parts.push(line.slice(last, match.index));
    }
    const tok = match[0];
    let cls = "";
    if (tok.startsWith("#") || tok.startsWith("//") || tok.startsWith("--")) {
      cls = "emr-tok-comment";
    } else if (tok.startsWith('"') || tok.startsWith("'") || tok.startsWith("`")) {
      cls = "emr-tok-string";
    } else if (/^\d/.test(tok)) {
      cls = "emr-tok-number";
    } else if (keywords.has(norm === "sql" ? tok.toUpperCase() : tok)) {
      cls = "emr-tok-keyword";
    }

    if (cls) {
      parts.push(
        <span key={`${lineKey}-${idx}`} className={cls}>
          {tok}
        </span>,
      );
    } else {
      parts.push(tok);
    }
    last = match.index + tok.length;
    idx += 1;
  }

  if (last < line.length) {
    parts.push(line.slice(last));
  }
  return parts.length ? parts : line;
}

async function copyTextSafely(text: string): Promise<boolean> {
  if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Fall through to execCommand fallback
    }
  }
  if (typeof document !== "undefined") {
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.setAttribute("readonly", "");
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    try {
      const ok = document.execCommand("copy");
      document.body.removeChild(textarea);
      return ok;
    } catch {
      document.body.removeChild(textarea);
    }
  }
  return false;
}

function CodeBlock({
  code,
  language,
  streaming,
}: {
  code: string;
  language: string;
  streaming?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const displayLang = language.trim() || "text";
  const lines = code.replace(/\n$/, "").split("\n");

  const handleCopy = async () => {
    const ok = await copyTextSafely(code.replace(/\n$/, ""));
    if (ok) {
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    }
  };

  return (
    <div className="emr-code-block" data-language={displayLang}>
      <div className="emr-code-header">
        <span className="emr-code-lang">
          <FileCode2 size={13} aria-hidden="true" />
          <span>{displayLang}</span>
          {streaming && <span className="emr-code-streaming">streaming</span>}
        </span>
        <button
          type="button"
          className="emr-copy-btn"
          onClick={handleCopy}
          aria-label={copied ? "Copied code" : `Copy ${displayLang} code`}
        >
          {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="emr-code-pre">
        <code>
          {lines.map((line, idx) => (
            <span key={idx} className="emr-code-line">
              {highlightLine(line, displayLang, `cl-${idx}`)}
              {idx < lines.length - 1 ? "\n" : ""}
            </span>
          ))}
        </code>
      </pre>
    </div>
  );
}

const EPISTEMIC_PREFIX_RE =
  /^(?:\*\*)?(Verified(?: implementation)?|Observed(?: runtime behavior)?|Inference|Recommendation)(?:\*\*)?:\s*(.*)$/i;

function renderEpistemicPrefix(
  text: string,
  keyPrefix: string,
  sources: EngineeringSource[],
  streaming = false,
): ReactNode {
  const match = text.match(EPISTEMIC_PREFIX_RE);
  if (!match) return renderInline(text, keyPrefix, sources, streaming);
  const rawTag = match[1].toLowerCase();
  const rest = match[2];
  const kind = rawTag.startsWith("verified")
    ? "verified"
    : rawTag.startsWith("observed")
      ? "observed"
      : rawTag.startsWith("inference")
        ? "inference"
        : "recommendation";
  const label =
    kind === "verified"
      ? "Verified"
      : kind === "observed"
        ? "Observed"
        : kind === "inference"
          ? "Inference"
          : "Recommendation";

  return (
    <>
      <span className={`emr-epistemic-badge emr-epistemic-badge--${kind}`}>{label}</span>{" "}
      {renderInline(rest, `${keyPrefix}-ep`, sources, streaming)}
    </>
  );
}

function StreamingWord({ word }: { word: string }) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const id = window.requestAnimationFrame(() => setVisible(true));
    return () => window.cancelAnimationFrame(id);
  }, []);
  return <span className={`t-stream-w${visible ? " is-in" : ""}`}>{word}</span>;
}

function renderStreamAwareText(
  text: string,
  keyPrefix: string,
  streaming?: boolean,
): ReactNode {
  if (!streaming) return text;
  const parts = text.split(/(\s+)/);
  return parts.map((part, idx) =>
    part && !/^\s+$/.test(part) ? (
      <StreamingWord key={`${keyPrefix}-sw-${idx}-${part.length}`} word={part} />
    ) : (
      part
    ),
  );
}

function renderInline(
  text: string,
  keyPrefix: string,
  sources: EngineeringSource[],
  streaming = false,
): ReactNode[] {
  const nodes: ReactNode[] = [];
  const pattern =
    /(\[[^\]]+\]\([^)\s]+\)|\*\*[^*\n]+?\*\*|\*[^*\n]+?\*|`[^`\n]+`)/g;
  let last = 0;
  let match: RegExpExecArray | null;
  let index = 0;

  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) {
      nodes.push(
        renderStreamAwareText(text.slice(last, match.index), `${keyPrefix}-t-${index}`, streaming),
      );
    }
    const token = match[0];
    if (token.startsWith("[")) {
      const linkMatch = token.match(/^\[([^\]]+)\]\(([^)\s]+)\)$/);
      if (linkMatch) {
        const [, label, rawHref] = linkMatch;
        const safe = sanitizeSafeUrl(rawHref);
        if (safe) {
          nodes.push(
            <a
              key={`${keyPrefix}-lnk-${index}`}
              href={safe.href}
              target={safe.external ? "_blank" : undefined}
              rel={safe.external ? "noreferrer noopener" : undefined}
              className="emr-inline-link"
            >
              {label}
            </a>,
          );
        } else {
          nodes.push(label);
        }
      } else {
        nodes.push(token);
      }
    } else if (token.startsWith("**")) {
      nodes.push(
        <strong key={`${keyPrefix}-b-${index}`}>
          {renderInline(token.slice(2, -2), `${keyPrefix}-bi-${index}`, sources)}
        </strong>,
      );
    } else if (token.startsWith("*")) {
      nodes.push(<em key={`${keyPrefix}-i-${index}`}>{token.slice(1, -1)}</em>);
    } else if (token.startsWith("`")) {
      const inner = token.slice(1, -1);
      const citation = resolveCitationLink(inner, sources);
      if (citation) {
        nodes.push(
          <a
            key={`${keyPrefix}-cit-${index}`}
            href={citation.href}
            target={citation.external ? "_blank" : undefined}
            rel={citation.external ? "noreferrer noopener" : undefined}
            className="emr-citation-link"
            title={`Open source ${citation.label}`}
          >
            <code>{citation.label}</code>
            {citation.external && <ExternalLink size={11} aria-hidden="true" />}
          </a>,
        );
      } else {
        nodes.push(
          <code key={`${keyPrefix}-c-${index}`} className="emr-inline-code">
            {inner}
          </code>,
        );
      }
    }
    last = match.index + token.length;
    index += 1;
  }

  if (last < text.length) {
    nodes.push(renderStreamAwareText(text.slice(last), `${keyPrefix}-tail`, streaming));
  }
  return nodes;
}

type ListItemNode = {
  indent: number;
  ordered: boolean;
  checked?: boolean;
  text: string;
};

function renderMarkdownSegment(
  segment: string,
  segIndex: number,
  sources: EngineeringSource[],
  streaming = false,
): ReactNode[] {
  const lines = segment.split("\n");
  const elements: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i += 1;
      continue;
    }

    // Horizontal rule
    if (/^\s*(?:---+|___+|\*\*\*+)\s*$/.test(line)) {
      elements.push(<hr key={`hr-${segIndex}-${i}`} className="emr-hr" />);
      i += 1;
      continue;
    }

    // Headings H1 - H4
    const headingMatch = line.match(/^(#{1,4})\s+(.*)$/);
    if (headingMatch) {
      const level = headingMatch[1].length as 1 | 2 | 3 | 4;
      const Tag = `h${level}` as "h1" | "h2" | "h3" | "h4";
      elements.push(
        <Tag key={`h-${segIndex}-${i}`} className={`emr-heading emr-heading--h${level}`}>
          {renderInline(headingMatch[2].trim(), `hi-${segIndex}-${i}`, sources)}
        </Tag>,
      );
      i += 1;
      continue;
    }

    // GFM Table
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$/.test(lines[i + 1])
    ) {
      const parseCells = (row: string) =>
        row
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => c.trim());
      const headers = parseCells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
        rows.push(parseCells(lines[i]));
        i += 1;
      }
      elements.push(
        <div key={`tbl-${segIndex}-${i}`} className="emr-table-wrap">
          <table className="emr-table">
            <thead>
              <tr>
                {headers.map((cell, ci) => (
                  <th key={ci}>{renderInline(cell, `th-${segIndex}-${i}-${ci}`, sources)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row, ri) => (
                <tr key={ri}>
                  {headers.map((_, ci) => (
                    <td key={ci}>
                      {renderInline(row[ci] ?? "", `td-${segIndex}-${i}-${ri}-${ci}`, sources)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      elements.push(
        <blockquote key={`bq-${segIndex}-${i}`} className="emr-blockquote">
          {quoteLines.map((ql, qi) => (
            <p key={qi}>{renderEpistemicPrefix(ql, `bqp-${segIndex}-${i}-${qi}`, sources)}</p>
          ))}
        </blockquote>,
      );
      continue;
    }

    // Lists (unordered, ordered, nested, task lists)
    const listMatch = line.match(/^(\s*)(?:([-*])\s+(?:\[([ xX])\]\s+)?|(\d+)\.\s+)(.*)$/);
    if (listMatch) {
      const items: ListItemNode[] = [];
      while (i < lines.length) {
        const lm = lines[i].match(/^(\s*)(?:([-*])\s+(?:\[([ xX])\]\s+)?|(\d+)\.\s+)(.*)$/);
        if (!lm) break;
        items.push({
          indent: lm[1].length,
          ordered: Boolean(lm[4]),
          checked: lm[3] !== undefined ? lm[3].toLowerCase() === "x" : undefined,
          text: lm[5],
        });
        i += 1;
      }

      const baseIndent = Math.min(...items.map((item) => item.indent));
      const rootOrdered = items[0].ordered;
      const ListTag = rootOrdered ? "ol" : "ul";
      elements.push(
        <ListTag key={`lst-${segIndex}-${i}`} className="emr-list">
          {items.map((item, li) => {
            const nested = item.indent > baseIndent;
            return (
              <li
                key={li}
                className={`emr-list-item${nested ? " emr-list-item--nested" : ""}${item.checked !== undefined ? " emr-list-item--task" : ""}`}
              >
                {item.checked !== undefined && (
                  <input
                    type="checkbox"
                    checked={item.checked}
                    readOnly
                    aria-label={item.checked ? "Completed task" : "Pending task"}
                    className="emr-task-checkbox"
                  />
                )}
                <span>{renderEpistemicPrefix(item.text, `li-${segIndex}-${i}-${li}`, sources)}</span>
              </li>
            );
          })}
        </ListTag>,
      );
      continue;
    }

    // Paragraph (combine consecutive plain lines until blank or block starter)
    const paraLines: string[] = [line];
    i += 1;
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4})\s+/.test(lines[i]) &&
      !/^\s*(?:---+|___+|\*\*\*+)\s*$/.test(lines[i]) &&
      !/^\s*>\s?/.test(lines[i]) &&
      !/^(\s*)(?:[-*]\s+|\d+\.\s+)/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i += 1;
    }

    const paragraphText = paraLines.join(" ");
    elements.push(
      <p key={`p-${segIndex}-${i}`} className={`emr-paragraph${streaming ? " t-stream" : ""}`}>
        {renderEpistemicPrefix(paragraphText, `pi-${segIndex}-${i}`, sources, streaming)}
      </p>,
    );
  }

  return elements;
}

function categorizeSource(source: EngineeringSource): string {
  if (source.status === "error" || source.error || source.type === "error" || source.type === "retrieval_error") {
    return "Retrieval failures";
  }
  const t = (source.type || "").toLowerCase();
  if (t.includes("file") || t.includes("directory")) return "Repository files retrieved";
  if (t.includes("doc") || t.includes("rag") || t.includes("note")) return "RAG document sources";
  if (t.includes("pull") || t === "pr") return "Pull request evidence";
  if (t.includes("workflow") || t.includes("ci") || t.includes("actions")) return "CI logs";
  return "GitHub API evidence";
}

export function EngineeringEvidencePanel({
  sources,
}: {
  sources: EngineeringSource[];
}) {
  const [expanded, setExpanded] = useState(false);
  if (!sources.length) return null;

  const grouped = new Map<string, EngineeringSource[]>();
  for (const src of sources) {
    const cat = categorizeSource(src);
    const list = grouped.get(cat) ?? [];
    list.push(src);
    grouped.set(cat, list);
  }
  const failureCount = grouped.get("Retrieval failures")?.length ?? 0;

  return (
    <div className="emr-evidence-panel">
      <button
        type="button"
        className="emr-evidence-toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((prev) => !prev)}
      >
        <ChevronDown
          size={13}
          aria-hidden="true"
          className={`emr-evidence-chevron${expanded ? " emr-evidence-chevron--open" : ""}`}
        />
        <span>
          Evidence · {sources.length} {sources.length === 1 ? "source" : "sources"}
        </span>
        {failureCount > 0 && (
          <span className="emr-evidence-error-pill">
            <AlertTriangle size={11} aria-hidden="true" />
            <span>{failureCount} unavailable</span>
          </span>
        )}
      </button>

      {expanded && (
        <div className="emr-evidence-groups">
          {Array.from(grouped.entries()).map(([category, items]) => (
            <div key={category} className="emr-evidence-group">
              <div className="emr-evidence-group-title">{category}</div>
              <ul className="emr-evidence-group-list">
                {items.map((item, idx) => {
                  const safe = sanitizeSafeUrl(item.url);
                  const display = item.commit_sha
                    ? `${item.label} (${item.commit_sha.slice(0, 7)})`
                    : item.label;
                  return (
                    <li key={`${category}-${idx}`} className="emr-evidence-item">
                      {safe ? (
                        <a
                          href={safe.href}
                          target={safe.external ? "_blank" : undefined}
                          rel={safe.external ? "noreferrer noopener" : undefined}
                        >
                          {display}
                        </a>
                      ) : (
                        <span className="emr-evidence-static">{display}</span>
                      )}
                      {item.error && <span className="emr-evidence-item-error">{item.error}</span>}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function EngineeringMessageRenderer({
  content,
  metadata,
}: {
  content: string;
  metadata?: EngineeringMessageMetadata;
}) {
  const sources = metadata?.sources ?? [];
  const layoutMode = detectAdaptiveLayout(content, metadata);
  const blocks = content.split(/```/);
  const elements: ReactNode[] = [];

  blocks.forEach((block, index) => {
    if (index % 2 === 1) {
      const newline = block.indexOf("\n");
      const lang = newline === -1 ? "" : block.slice(0, newline).trim();
      const code = newline === -1 ? block : block.slice(newline + 1);
      const isUnclosedStreamingFence = Boolean(metadata?.streaming) && index === blocks.length - 1;
      elements.push(
        <CodeBlock
          key={`code-${index}`}
          code={code}
          language={lang}
          streaming={isUnclosedStreamingFence}
        />,
      );
      return;
    }
    elements.push(...renderMarkdownSegment(block, index, sources, Boolean(metadata?.streaming)));
  });

  return (
    <div
      className={`message-text message-text--rich emr-root emr-layout--${layoutMode}`}
      data-layout={layoutMode}
    >
      {elements}
    </div>
  );
}

