import type { ReactNode } from "react";

/** O que a prévia precisa para mostrar menções e emojis do servidor com nome. */
export type MdContext = {
  /** ID do Discord da pessoa → nome. */
  names: Record<string, string>;
  /** ID do cargo → nome e cor (0 = sem cor). */
  roles: Record<string, { name: string; color: number }>;
};

export const emojiUrl = (id: string, animated?: boolean) =>
  `https://cdn.discordapp.com/emojis/${id}.${animated ? "gif" : "png"}`;

// Ordem importa: escape, código, link, menções, emoji do servidor, data, negrito, sublinhado, riscado, itálico, URL.
const INLINE = new RegExp([
  /\\([\\*_~`[\]<>|#-])/.source,
  /`([^`\n]+)`/.source,
  /\[([^\]\n]+)\]\(<?(https?:\/\/[^)\s>]+)>?\)/.source,
  /<@!?(\d+)>/.source,
  /<@&(\d+)>/.source,
  /<(a?):(\w+):(\d+)>/.source,
  /<t:(\d+)(?::[tTdDfFR])?>/.source,
  /\*\*([\s\S]+?)\*\*/.source,
  /__([\s\S]+?)__/.source,
  /~~([\s\S]+?)~~/.source,
  /\*([^*\s](?:[^*]*?[^*\s])?)\*/.source,
  /\b_([^_\s](?:[^_]*?[^_\s])?)_\b/.source,
  /(https?:\/\/[^\s<]+[^\s<.,:;"')\]])/.source,
].join("|"), "g");

/** Texto de uma linha com a formatação do Discord: **negrito**, *itálico*, __sublinhado__, ~~riscado~~, `código`,
 * [links](https://…), menções (<@id>, <@&id>) e emojis do servidor (<:nome:id>). */
export function inline(text: string, ctx: MdContext): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let k = 0;
  for (const m of text.matchAll(INLINE)) {
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    last = at + m[0].length;
    const key = k++;
    if (m[1] !== undefined) out.push(m[1]);
    else if (m[2] !== undefined) out.push(<code key={key} className="dc-code">{m[2]}</code>);
    else if (m[3] !== undefined) out.push(<span key={key} className="dc-link" title={m[4]}>{inline(m[3], ctx)}</span>);
    else if (m[5] !== undefined) out.push(<span key={key} className="dc-mention">@{ctx.names[m[5]] ?? "usuário"}</span>);
    else if (m[6] !== undefined) {
      const role = ctx.roles[m[6]];
      const color = role?.color ? `#${role.color.toString(16).padStart(6, "0")}` : undefined;
      out.push(<span key={key} className="dc-mention" style={color ? { color, background: `${color}26` } : undefined}>
        @{role?.name ?? "cargo"}</span>);
    } else if (m[9] !== undefined) {
      out.push(<img key={key} className="dc-emoji" src={emojiUrl(m[9], m[7] === "a")} alt={`:${m[8]}:`} title={`:${m[8]}:`} />);
    } else if (m[10] !== undefined) out.push(<span key={key} className="dc-time">{stamp(Number(m[10]))}</span>);
    else if (m[11] !== undefined) out.push(<strong key={key}>{inline(m[11], ctx)}</strong>);
    else if (m[12] !== undefined) out.push(<u key={key}>{inline(m[12], ctx)}</u>);
    else if (m[13] !== undefined) out.push(<s key={key}>{inline(m[13], ctx)}</s>);
    else if (m[14] !== undefined) out.push(<em key={key}>{inline(m[14], ctx)}</em>);
    else if (m[15] !== undefined) out.push(<em key={key}>{inline(m[15], ctx)}</em>);
    else if (m[16] !== undefined) out.push(<span key={key} className="dc-link">{m[16]}</span>);
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const stamp = (s: number) => new Date(s * 1000).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" });

type Block =
  | { t: "code"; text: string }
  | { t: "h"; level: number; text: string }
  | { t: "sub"; text: string }
  | { t: "quote"; lines: string[] }
  | { t: "p"; text: string };

function blocks(text: string): Block[] {
  const lines = text.split("\n");
  const out: Block[] = [];
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (l.startsWith("```")) {
      const body: string[] = [];
      const rest = l.slice(3);
      if (rest.endsWith("```") && rest.length >= 3) { out.push({ t: "code", text: rest.slice(0, -3) }); continue; }
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      out.push({ t: "code", text: body.join("\n") });
      continue;
    }
    const h = /^(#{1,3}) (.*)$/.exec(l);
    if (h) { out.push({ t: "h", level: h[1].length, text: h[2] }); continue; }
    if (l.startsWith("-# ")) { out.push({ t: "sub", text: l.slice(3) }); continue; }
    if (l.startsWith("> ") || l === ">") {
      const prev = out[out.length - 1];
      const line = l.slice(2);
      if (prev?.t === "quote") prev.lines.push(line); else out.push({ t: "quote", lines: [line] });
      continue;
    }
    out.push({ t: "p", text: l });
  }
  return out;
}

/** Bloco de texto do Discord: as linhas com `### título`, `-# subtexto`, `> citação` e blocos de ``` código. */
export function Markdown({ text, ctx }: { text: string; ctx: MdContext }) {
  return (
    <div className="dc-md">
      {blocks(text).map((b, i) => {
        if (b.t === "code") return <pre key={i} className="dc-pre">{b.text}</pre>;
        if (b.t === "h") return <div key={i} className={`dc-h${b.level}`}>{inline(b.text, ctx)}</div>;
        if (b.t === "sub") return <div key={i} className="dc-sub">{inline(b.text, ctx)}</div>;
        if (b.t === "quote") {
          return <blockquote key={i} className="dc-quote">
            {b.lines.map((l, j) => <div key={j}>{l ? inline(l, ctx) : " "}</div>)}</blockquote>;
        }
        return <div key={i} className="dc-p">{b.text ? inline(b.text, ctx) : " "}</div>;
      })}
    </div>
  );
}
