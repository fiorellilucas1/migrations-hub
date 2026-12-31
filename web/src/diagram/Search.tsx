import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent } from "react";
import { Icon } from "../components/Icon";
import { nameOf, plural, schemaOf, search, type Found, type Match, type Model } from "./model";

const MAX = 60, TYPING_MS = 220;

/** Uma linha da lista. `group`: a coluna está em várias tabelas, e a linha abre a lista delas. */
type Option = { key: string; section: Found["kind"]; schema?: string; match?: Match; group?: { column: string; ids: string[] }; inside?: boolean };
const TITLES: Record<Found["kind"], string> = { schema: "Schemas", table: "Tabelas", column: "Colunas" };

function toOptions(found: Found[], opened: Set<string>): Option[] {
  return found.flatMap((f): Option[] => {
    if (f.kind === "schema") return [{ key: `s:${f.schema}`, section: "schema", schema: f.schema }];
    if (f.kind === "table") return [{ key: f.id, section: "table", match: { id: f.id } }];
    const { column, ids } = f, rows = ids.map((id): Option => ({ key: `${id}.${column}`, section: "column", match: { id, column }, inside: ids.length > 1 }));
    return ids.length === 1 ? rows : [{ key: `c:${column}`, section: "column", group: { column, ids } }, ...(opened.has(column) ? rows : [])];
  });
}

/** O pedaço do nome que bateu com o que foi digitado. */
function Marked({ text, query }: { text: string; query: string }) {
  const q = query.trim().toLowerCase(), i = Math.max(text.toLowerCase().indexOf(q.replace(/\s+/g, "_")), 0), n = text.toLowerCase().includes(q.replace(/\s+/g, "_")) ? q.length : 0;
  return <>{text.slice(0, i)}<mark>{text.slice(i, i + n)}</mark>{text.slice(i + n)}</>;
}

/**
 * O localizador: acha schema, tabela ou coluna e leva até lá. No Schema inteiro, a tela já vai enquanto se digita (`live`);
 * Enter e Shift+Enter passam pelos resultados. `/` e Ctrl+F põem o cursor aqui.
 */
export function Search({ model, colors, schema, live, canFly, go, openSchema, onMatches, onClear }: {
  model: Model; colors: Map<string, string>; schema: string | null; live: boolean;
  /** A tabela está na tela agora? */
  canFly: (id: string) => boolean;
  /** Vai até o resultado. Devolve `true` se a tela mudou de assunto e a busca deve fechar. */
  go: (m: Match) => boolean; openSchema: (schema: string) => void; onMatches: (ids: Set<string>) => void; onClear: () => void;
}) {
  const id = useId(), input = useRef<HTMLInputElement>(null), list = useRef<HTMLUListElement>(null);
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const [open, setOpen] = useState(false);
  const [opened, setOpened] = useState<Set<string>>(new Set());   // as colunas com a lista de tabelas aberta
  const went = useRef(false);   // o resultado atual já foi visitado: Enter vai ao próximo
  const timer = useRef(0);

  const found = useMemo(() => search(model, query, schema), [model, query, schema]);
  const options = useMemo(() => toOptions(found, opened), [found, opened]);
  const at = Math.min(index, Math.max(options.length - 1, 0)), active = options[at];

  // No desenho acende o que a pessoa procura: as tabelas com esse nome. As colunas só contam se nenhuma tabela bateu, ou na linha delas.
  const lit = useMemo(() => {
    if (active?.group) return active.group.ids;
    if (active?.schema) return model.bySchema.get(active.schema) ?? [];
    const tables = found.flatMap((f) => (f.kind === "table" ? [f.id] : []));
    return active?.match?.column ? [active.match.id] : tables;
  }, [found, active, model]);
  const report = useRef(onMatches);
  report.current = onMatches;
  useEffect(() => report.current(new Set(lit)), [lit]);

  function type(text: string) {
    clearTimeout(timer.current);
    setQuery(text); setIndex(0); setOpened(new Set()); setOpen(text.trim().length > 1);
    went.current = false;
    if (!live) return;
    const first = toOptions(search(model, text, schema), new Set()).findIndex((o) => canFly(o.match?.id ?? o.group?.ids[0] ?? ""));
    if (first >= 0) timer.current = window.setTimeout(() => {
      const o = toOptions(search(model, text, schema), new Set())[first];
      go(o.match ?? { id: o.group!.ids[0], column: o.group!.column });
      if (o.match) { setIndex(first); went.current = true; }
    }, TYPING_MS);
  }
  const clear = () => { clearTimeout(timer.current); setQuery(""); setIndex(0); setOpen(false); setOpened(new Set()); went.current = false; };
  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest" }); }, [at, open, opened]);
  useEffect(() => {
    const keys = (e: globalThis.KeyboardEvent) => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName ?? "");
      if (((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "f") || (e.key === "/" && !typing)) { e.preventDefault(); input.current?.focus(); input.current?.select(); }
    };
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, []);

  /** Vai até a linha `i`. A de uma coluna repetida só abre (ou fecha) a lista de tabelas dela. */
  function visit(i: number) {
    const o = options[i];
    if (!o) return;
    clearTimeout(timer.current);
    setIndex(i); went.current = true;
    if (o.group) {
      const next = new Set(opened);
      if (!next.delete(o.group.column)) next.add(o.group.column);
      setOpened(next); setOpen(true);
      return;
    }
    setOpen(false);   // a lista sai da frente do que foi achado
    if (o.schema) { openSchema(o.schema); clear(); input.current?.blur(); } else if (go(o.match!)) { clear(); input.current?.blur(); }
  }
  const step = (d: number) => {
    if (!options.length) return;
    // Uma lista de tabelas já aberta não fecha ao passar por ela: segue para a próxima linha.
    let i = went.current ? (at + d + options.length) % options.length : at;
    if (options[i].group && opened.has(options[i].group!.column)) i = (i + d + options.length) % options.length;
    visit(i);
  };
  function keys(e: KeyboardEvent) {
    if (e.key === "Enter") { e.preventDefault(); step(e.shiftKey ? -1 : 1); }
    else if (e.key === "Escape") { e.preventDefault(); clear(); onClear(); }
    else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && options.length) {
      e.preventDefault(); setOpen(true);
      setIndex((at + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length); went.current = false;
    }
  }

  const shown = options.slice(0, Math.max(MAX, at + 1));
  return (
    <div className="dg-search">
      <input ref={input} type="search" role="combobox" aria-label="Buscar tabela ou coluna" placeholder="Buscar tabela ou coluna" autoComplete="off" spellCheck={false}
        aria-expanded={open} aria-controls={`${id}-list`} aria-autocomplete="list" aria-activedescendant={open && active ? `${id}-${at}` : undefined}
        value={query} onChange={(e) => type(e.target.value)} onKeyDown={keys} onBlur={() => setOpen(false)} onFocus={() => setOpen(query.trim().length > 1)} />
      <span className="dg-count" role="status">{options.length ? `${(at + 1).toLocaleString("pt-BR")} de ${options.length.toLocaleString("pt-BR")}` : ""}</span>
      <button type="button" aria-label="Resultado anterior" disabled={options.length < 2} onClick={() => step(-1)}><Icon name="down" size={16} className="flip" /></button>
      <button type="button" aria-label="Próximo resultado" disabled={options.length < 2} onClick={() => step(1)}><Icon name="down" size={16} /></button>
      {open && (
        <ul id={`${id}-list`} ref={list} className="dg-found" role="listbox" aria-label="Resultados">
          {shown.flatMap((o, i) => {
            const { match, group } = o, home = o.schema ?? (match && schemaOf(match.id));
            const row = (
              <li key={o.key} id={`${id}-${i}`} role="option" aria-selected={i === at} aria-expanded={group ? opened.has(group.column) : undefined} className={o.inside ? "inside" : undefined}
                onMouseDown={(e) => { e.preventDefault(); visit(i); }}>
                <span className="mono">
                  {o.schema && <Marked text={o.schema} query={query} />}
                  {match && !o.inside && <Marked text={match.column ?? nameOf(match.id)} query={query} />}
                  {match?.column && <span className={o.inside ? undefined : "muted"}>{o.inside ? nameOf(match.id) : ` em ${nameOf(match.id)}`}</span>}
                  {group && <Marked text={group.column} query={query} />}
                </span>
                {group ? <span className="muted dg-many">em {plural(group.ids.length, "tabela", "tabelas")}<Icon name="down" size={14} className={opened.has(group.column) ? "flip" : undefined} /></span>
                  : o.schema ? <span className="muted">{plural(model.bySchema.get(o.schema)!.length, "tabela", "tabelas")}</span>
                    : <span className="dg-schema" style={{ "--c": colors.get(home!) } as CSSProperties}>{home}</span>}
              </li>
            );
            return i && shown[i - 1].section === o.section ? [row] : [<li key={o.section} className="dg-section" role="presentation">{TITLES[o.section]}</li>, row];
          })}
          {options.length > shown.length && <li className="muted small" role="presentation">Mais {(options.length - shown.length).toLocaleString("pt-BR")}. Continue digitando.</li>}
          {!options.length && <li className="muted small" role="presentation">Nenhuma tabela ou coluna com esse nome.</li>}
        </ul>
      )}
    </div>
  );
}
