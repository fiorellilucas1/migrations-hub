import type { ReactNode } from "react";
import { SqlPre } from "../Code";

/** Um nó do documento do Jira (Atlassian Document Format), como a API devolve. */
export type AdfNode = {
  type?: string;
  text?: string;
  attrs?: Record<string, unknown>;
  marks?: { type?: string; attrs?: Record<string, unknown> }[];
  content?: AdfNode[];
};

const str = (v: unknown) => (typeof v === "string" ? v : "");
/** Só links http(s): nada de javascript: e afins vindos do Jira. */
export const safeHref = (v: unknown) => (/^https?:\/\//i.test(str(v)) ? str(v) : null);

/**
 * Desenha a descrição ou um comentário do Jira com elementos do React: o texto nunca vira HTML. Os nós que o hub
 * não conhece mostram o que têm dentro. Anexos e imagens ficam no Jira (aparece um aviso no lugar).
 */
export function Adf({ doc }: { doc: unknown }) {
  const root = doc as AdfNode | null;
  if (!root?.content?.length) return <p className="muted">Sem descrição.</p>;
  return <div className="adf">{kids(root)}</div>;
}

function kids(n: AdfNode): ReactNode[] {
  return (n.content ?? []).map((c, i) => <Node key={i} n={c} />);
}

function Node({ n }: { n: AdfNode }): ReactNode {
  const a = n.attrs ?? {};
  switch (n.type) {
    case "text": return <Text n={n} />;
    case "paragraph": return <p>{kids(n)}</p>;
    case "heading": {
      const level = Math.min(6, Math.max(3, Number(a.level ?? 3) + 2));
      const H = `h${level}` as "h3";
      return <H>{kids(n)}</H>;
    }
    case "bulletList": return <ul>{kids(n)}</ul>;
    case "orderedList": return <ol start={Number(a.order ?? 1) || 1}>{kids(n)}</ol>;
    case "listItem": return <li>{kids(n)}</li>;
    case "taskList": return <ul className="adf-tasks">{kids(n)}</ul>;
    case "taskItem": return <li><input type="checkbox" checked={a.state === "DONE"} readOnly aria-label="Item" /> {kids(n)}</li>;
    case "blockquote": return <blockquote>{kids(n)}</blockquote>;
    case "codeBlock": {
      const text = (n.content ?? []).map((c) => c.text ?? "").join("");
      return /sql/i.test(str(a.language)) ? <SqlPre sql={text} /> : <pre className="code">{text}</pre>;
    }
    case "rule": return <hr />;
    case "hardBreak": return <br />;
    case "panel": return <div className={`adf-panel ${str(a.panelType)}`}>{kids(n)}</div>;
    case "expand": case "nestedExpand":
      return <details className="adf-expand"><summary>{str(a.title) || "Mais"}</summary>{kids(n)}</details>;
    case "table": return <div className="adf-table"><table><tbody>{kids(n)}</tbody></table></div>;
    case "tableRow": return <tr>{kids(n)}</tr>;
    case "tableHeader": return <th>{kids(n)}</th>;
    case "tableCell": return <td>{kids(n)}</td>;
    case "mention": return <span className="adf-mention">{str(a.text) || "@alguém"}</span>;
    case "emoji": return <>{str(a.text) || str(a.shortName)}</>;
    case "status": return <span className="jira-lozenge">{str(a.text)}</span>;
    case "date": {
      const t = Number(a.timestamp);
      return <>{Number.isFinite(t) ? new Date(t).toLocaleDateString("pt-BR") : ""}</>;
    }
    case "inlineCard": case "blockCard": case "embedCard": {
      const href = safeHref(a.url);
      return href ? <a href={href} target="_blank" rel="noopener noreferrer">{href}</a> : null;
    }
    case "mediaSingle": case "mediaGroup": case "media": case "mediaInline":
      return <span className="adf-media muted small">[anexo: veja no Jira]</span>;
    default: return n.content ? <>{kids(n)}</> : null;
  }
}

function Text({ n }: { n: AdfNode }) {
  let out: ReactNode = n.text ?? "";
  for (const m of n.marks ?? []) {
    if (m.type === "strong") out = <strong>{out}</strong>;
    else if (m.type === "em") out = <em>{out}</em>;
    else if (m.type === "code") out = <code>{out}</code>;
    else if (m.type === "strike") out = <s>{out}</s>;
    else if (m.type === "underline") out = <u>{out}</u>;
    else if (m.type === "link") {
      const href = safeHref(m.attrs?.href);
      if (href) out = <a href={href} target="_blank" rel="noopener noreferrer">{out}</a>;
    }
  }
  return <>{out}</>;
}
