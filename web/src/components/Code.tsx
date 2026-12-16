import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { formatSql } from "../sqlFormat";

/*
 * Cores no SQL e no diff, sem biblioteca: um tokenizador por regex que só separa comentário, texto,
 * identificador entre aspas, número e palavra. As palavras são comparadas com as listas abaixo.
 * Comandos que apagam (DROP, TRUNCATE, DELETE) ficam em vermelho.
 */

const KEYWORDS = new Set(`
  select from where insert into values update set delete create alter drop table index view function procedure
  add column constraint primary key foreign references not null default unique on cascade restrict if exists
  rename to type using concurrently schema sequence as and or in is begin commit rollback returns language replace
  grant revoke check valid validate trigger execute with order by group limit join left inner outer only owner
  comment extension materialized temporary temp collate generated always identity no action deferrable initially
  deferred immediate do declare end return returning case when then else for each row before after of
`.trim().split(/\s+/));

const TYPES = new Set(`
  int int2 int4 int8 integer bigint smallint text varchar char character boolean bool timestamp timestamptz date time
  timetz interval numeric decimal uuid jsonb json serial bigserial smallserial real double precision bytea inet citext
  varying zone without
`.trim().split(/\s+/));

const DANGER = new Set(["drop", "truncate", "delete"]);
const LITERALS = new Set(["true", "false", "null"]);

const TOKEN = /(--[^\n]*|\/\*[\s\S]*?\*\/)|('(?:[^']|'')*')|("(?:[^"]|"")*")|(\b\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_$]*)/g;

export function highlightSql(sql: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let i = 0;
  for (const m of sql.matchAll(TOKEN)) {
    const at = m.index ?? 0;
    if (at > last) out.push(sql.slice(last, at));
    const [text, comment, str, quoted, num, word] = m;
    let cls: string | null = null;
    if (comment) cls = "tok-com";
    else if (str) cls = "tok-str";
    else if (quoted) cls = null;
    else if (num) cls = "tok-num";
    else if (word) {
      const w = word.toLowerCase();
      cls = DANGER.has(w) ? "tok-danger" : LITERALS.has(w) ? "tok-num" : KEYWORDS.has(w) ? "tok-kw" : TYPES.has(w) ? "tok-type" : null;
    }
    out.push(cls ? <span key={i++} className={cls}>{text}</span> : text);
    last = at + text.length;
  }
  if (last < sql.length) out.push(sql.slice(last));
  return out;
}

/** Copia o texto. Sem a área de transferência (http fora do localhost, permissão negada), diz que não copiou. */
export function CopyButton({ text, label = "Copiar o SQL" }: { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle");
  const timer = useRef<ReturnType<typeof setTimeout>>();
  useEffect(() => () => clearTimeout(timer.current), []);
  async function copy() {
    let ok = false;
    try { if (navigator.clipboard) { await navigator.clipboard.writeText(text); ok = true; } } catch { /* sem permissão */ }
    setState(ok ? "ok" : "fail");
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 1500);
  }
  return (
    <button type="button" className="copy-btn" aria-label={label} onClick={copy}>
      {state === "ok" ? "Copiado" : state === "fail" ? "Não copiou" : "Copiar"}
    </button>
  );
}

/** SQL identado e colorido, sem moldura nem botão. */
export function SqlPre({ sql }: { sql: string }) {
  const text = useMemo(() => formatSql(sql), [sql]);
  return <pre className="code">{highlightSql(text)}</pre>;
}

/** Bloco de SQL identado, com cores e o botão de copiar (copia o que está na tela). */
export function SqlBlock({ sql }: { sql: string }) {
  return (
    <div className="code-box">
      <SqlPre sql={sql} />
      <CopyButton text={formatSql(sql)} />
    </div>
  );
}

/** Diff do schema: linhas com + em verde, com - em vermelho. */
export function DiffBlock({ diff }: { diff: string }) {
  return (
    <pre className="code diff">
      {diff.split("\n").map((line, i) => {
        const cls = /^\+(?!\+\+)/.test(line) ? "add" : /^-(?!--)/.test(line) ? "del" : /^@@/.test(line) ? "hunk" : "";
        return <span key={i} className={`line ${cls}`}>{line}{"\n"}</span>;
      })}
    </pre>
  );
}
