import { Fragment, useEffect, useState, type PointerEvent as RPointerEvent } from "react";
import type { Standard } from "../../standards";
import type { GuidedOp } from "../../types";
import { newOp, type OpType } from "./catalog";
import { ColumnEdit } from "./ColumnEdit";
import { OpEditor } from "./OpEditor";
import { key, tableOps, type Eff, type Mark, type Table } from "./schema";

type Where = "schema" | "table" | "column" | "sequence" | "free";
type Draft = { op: GuidedOp; where: Where; index?: number };  // index: operação da requisição sendo editada
const COLUMN_OPS = ["rename_column", "set_not_null", "drop_not_null", "set_default"];
const SCHEMA_OPS = ["create_table", "create_sequence"];
const MAX_MATCHES = 50;
const TABLES_MIN = 280;  // largura padrão (e mínima) da coluna de tabelas
const TABLES_MAX = 640;
type Tab = "columns" | "indexes" | "sequences";
/** Sequências que a tabela usa: as do default `nextval('schema.seq')` das colunas. */
const usedSequences = (t: Table) => t.columns.flatMap((c) => {
  const m = /nextval\('([^']+)'/.exec(c.default ?? "");
  if (!m) return [];
  const name = m[1].includes(".") ? m[1] : `${t.schema}.${m[1]}`;
  return [{ sequence: name, column: c.name }];
});
const tag = (m: Mark) => (m === "new" ? <span className="mark-tag new">nova</span> : m === "changed" ? <span className="mark-tag changed">alterada</span> : null);

/**
 * Modo guiado pelo schema do escopo (layout AB1): schemas e tabelas em cascata à esquerda; a tabela escolhida
 * aberta ao lado com as ações da tabela, as colunas e os índices. Clicar numa coluna abre, na própria linha,
 * as operações dela. Tabela e coluna vêm preenchidas; o formulário pede só o resto.
 */
export function SchemaBrowser({ eff, count, onAdd, editing = null, onSave, onCancelEdit, onPending, standards }: {
  eff: Eff; count: number; onAdd: (ops: GuidedOp[]) => void;
  editing?: { index: number; op: GuidedOp } | null;
  onSave?: (index: number, op: GuidedOp) => void; onCancelEdit?: () => void;
  standards?: Standard[];
  onPending?: (pending: boolean) => void;  // há operação aberta que ainda não foi para a requisição
}) {
  const [schema, setSchema] = useState<string>(eff.schemas[0] ?? "");
  const [tableKey, setTableKey] = useState<string | null>(null);
  const [column, setColumn] = useState<string | null>(null);
  const [sequence, setSequence] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [colDirty, setColDirty] = useState(false);
  const pending = !!draft || colDirty;
  useEffect(() => { onPending?.(pending); }, [pending]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => onPending?.(false), []); // eslint-disable-line react-hooks/exhaustive-deps
  // null: ninguém arrastou; a coluna encolhe sozinha em tela estreita (ver gridTemplateColumns).
  const [dragged, setTablesWidth] = useState<number | null>(null);
  const tablesWidth = dragged ?? TABLES_MIN;
  const [tab, setTab] = useState<Tab>("columns");
  const clampWidth = (w: number) => Math.min(TABLES_MAX, Math.max(TABLES_MIN, Math.round(w)));

  // Arrastar a borda da coluna de tabelas estica a coluna (nunca abaixo da largura padrão).
  function startResize(e: RPointerEvent<HTMLDivElement>) {
    // a largura de agora na tela: em tela estreita a coluna está menor que a padrão
    const startX = e.clientX, startW = (e.currentTarget.previousElementSibling as HTMLElement | null)?.offsetWidth || tablesWidth;
    const min = Math.min(TABLES_MIN, startW);
    const move = (ev: PointerEvent) => setTablesWidth(Math.min(TABLES_MAX, Math.max(min, Math.round(startW + ev.clientX - startX))));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    e.preventDefault();
  }

  // Clicar numa operação da requisição (na lateral) a abre aqui, no lugar dela: a tabela e a coluna da
  // operação ficam escolhidas, e o editor é o mesmo da criação.
  useEffect(() => {
    if (!editing) { setDraft((d) => (d?.index !== undefined ? null : d)); return; }
    const o = editing.op as any;
    let where: Where = "free";
    setQ(""); setSequence(null); setColumn(null); setTableKey(null);
    if (SCHEMA_OPS.includes(o.type)) {
      const prefix = String(o.table ?? o.sequence ?? "").split(".")[0];
      if (eff.schemas.includes(prefix)) { setSchema(prefix); where = "schema"; }
    } else if (o.type === "rename_sequence") {
      setSequence(o.sequence); setSchema(String(o.sequence).split(".")[0]); where = "sequence";
    } else {
      const t = eff.tables.find((x) => key(x) === o.table || (!String(o.table).includes(".") && key(x) === `public.${o.table}`));
      if (t) {
        setTableKey(key(t)); setSchema(t.schema);
        if (COLUMN_OPS.includes(o.type) && t.columns.some((c) => c.name === o.column)) { setColumn(o.column); where = "column"; }
        else where = "table";
      }
    }
    setDraft({ op: editing.op, where, index: editing.index });
  }, [editing?.index]); // eslint-disable-line react-hooks/exhaustive-deps

  const table = eff.tables.find((t) => key(t) === tableKey) ?? null;
  const query = q.trim().toLowerCase();
  const tables = query
    ? eff.tables.filter((t) => key(t).toLowerCase().includes(query) || t.columns.some((c) => `${key(t)}.${c.name}`.toLowerCase().includes(query))).slice(0, MAX_MATCHES)
    : eff.tables.filter((t) => t.schema === schema);
  const sequences = query ? [] : eff.sequences.filter((s) => s.schema === schema);
  const n = draft?.index ?? count; // índice (0-based) da operação editada ou da nova
  const options = {
    columns: table?.columns.map((c) => c.name) ?? [],
    tables: eff.tables.map(key),
    columnsOf: (t: string) => eff.tables.find((x) => key(x) === t)?.columns.map((c) => c.name) ?? [],
    ...(draft?.where === "column" ? { columnType: table?.columns.find((c) => c.name === column)?.type ?? null } : {}),
  };

  // Fechar o editor de uma operação da requisição avisa a lateral (que tira o destaque dela).
  function clearDraft() { if (draft?.index !== undefined) onCancelEdit?.(); setDraft(null); }
  function pickTable(t: Table) { setTableKey(key(t)); setSchema(t.schema); setColumn(null); setSequence(null); setTab("columns"); clearDraft(); }
  function start(type: OpType, where: Where, fill: Record<string, unknown>) {
    if (draft?.index !== undefined) onCancelEdit?.();
    setDraft({ op: { ...newOp(type), ...fill } as GuidedOp, where });
  }
  // Criar no schema escolhido: o nome já vem com o schema na frente.
  function create(type: "create_table" | "create_sequence") {
    setTableKey(null); setSequence(null);
    start(type, "schema", { [type === "create_table" ? "table" : "sequence"]: `${schema}.` });
  }
  function add(op: GuidedOp) {
    if (draft?.index !== undefined) onSave?.(draft.index, op); else onAdd([op]);
    setDraft(null);
  }

  const draftEditor = (hide: string[]) => draft && (
    <div className="draft panel" aria-label={draft.index !== undefined ? `Editar operação ${draft.index + 1}` : "Nova operação"}>
      {draft.index !== undefined && <span className="eyebrow">Editando a operação {draft.index + 1}</span>}
      <OpEditor key={`${draft.op.type}-${draft.index ?? "nova"}`} op={draft.op} index={n} hide={hide} options={options} standards={standards} onChange={(op) => setDraft({ ...draft, op })}
        schemaLock={draft.where === "schema" ? schema : undefined} />
      <div className="row">
        <button type="button" className="primary" onClick={() => add(draft.op)}>
          {draft.index !== undefined ? "Salvar alteração" : "Adicionar à requisição"}
        </button>
        <button type="button" onClick={clearDraft}>Cancelar</button>
      </div>
    </div>
  );

  return (
    <section className="panel schema-browser" aria-label="Schema do escopo"
      style={{ gridTemplateColumns: `minmax(130px, 160px) ${dragged === null ? `clamp(210px, 18vw - 40px, ${TABLES_MIN}px)` : `${dragged}px`} 6px minmax(0, 1fr)` }}>
      <div className="sb-col" aria-label="Schemas">
        <input aria-label="Buscar no schema" placeholder="Buscar…" title="Buscar tabela ou coluna" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="eyebrow">Schemas</span>
        {eff.schemas.map((s) => (
          <button key={s} type="button" className={`sb-item mono ${!query && s === schema ? "on" : ""}`} aria-pressed={!query && s === schema}
            onClick={() => { setQ(""); setSchema(s); setTableKey(null); setSequence(null); clearDraft(); }}>{s} ›</button>
        ))}
      </div>

      <div className="sb-col" aria-label="Tabelas">
        <div className="sb-head">
          <span>{query ? "Encontradas" : <>Tabelas<span className="sb-head-schema"> em <span className="mono sb-head-accent">{schema}</span></span></>} <span className="muted">· {tables.length}</span></span>
          {!query && <button type="button" className="primary" aria-label="Criar tabela" onClick={() => create("create_table")}>+ Criar</button>}
        </div>
        {tables.map((t) => (
          <button key={key(t)} type="button" className={`sb-item mono mark-${t.mark} ${key(t) === tableKey ? "on" : ""}`}
            aria-pressed={key(t) === tableKey} title={key(t)} onClick={() => pickTable(t)}>{query ? key(t) : t.name}</button>
        ))}
        {!tables.length && <span className="muted small">Nenhuma tabela.</span>}
        {!query && (
          <>
            <div className="sb-head sb-head-mid">
              <span>Sequências <span className="muted">· {sequences.length}</span></span>
              <button type="button" className="primary" aria-label="Criar sequência" onClick={() => create("create_sequence")}>+ Criar</button>
            </div>
            {sequences.map((s) => (
              <button key={s.name} type="button" className={`sb-item mono mark-${s.mark} ${sequence === `${s.schema}.${s.name}` ? "on" : ""}`}
                onClick={() => { setTableKey(null); setSequence(`${s.schema}.${s.name}`); clearDraft(); }}>{s.name}</button>
            ))}
          </>
        )}
      </div>

      <div className="sb-resize" role="separator" aria-orientation="vertical" aria-label="Largura da coluna de tabelas"
        aria-valuenow={tablesWidth} aria-valuemin={TABLES_MIN} aria-valuemax={TABLES_MAX} tabIndex={0}
        onPointerDown={startResize} onDoubleClick={() => setTablesWidth(null)}
        onKeyDown={(e) => {
          if (e.key === "ArrowRight") setTablesWidth((w) => clampWidth((w ?? TABLES_MIN) + 20));
          else if (e.key === "ArrowLeft") setTablesWidth((w) => clampWidth((w ?? TABLES_MIN) - 20));
          else return;
          e.preventDefault();
        }} />

      <div className="sb-detail" aria-label="Detalhe">
        {sequence && (
          <>
            <h2 className="mono">{sequence}</h2>
            <div className="row"><button type="button" onClick={() => start("rename_sequence", "sequence", { sequence })}>Renomear sequência</button></div>
            {draft?.where === "sequence" && draftEditor(["sequence"])}
          </>
        )}
        {!table && !sequence && (draft?.where === "schema" || draft?.where === "free" ? draftEditor([]) : <p className="muted">Escolha uma tabela para ver as colunas e as operações.</p>)}
        {table && (
          <>
            <div className="sb-detail-head">
              <div className="row" style={{ alignItems: "baseline" }}>
                <h2 className="mono" style={{ margin: 0 }}>{key(table)}</h2>{tag(table.mark)}
              </div>
              <div className="row sb-actions" aria-label="Operações da tabela">
                {tableOps(table).map((a) => (
                  <button key={a.type} type="button" disabled={!!a.off} title={a.off}
                    className={a.type === "add_column" ? "primary" : undefined}
                    onClick={() => { setColumn(null); start(a.type, "table", { table: key(table) }); }}>
                    {a.label}{a.off ? ` · ${a.off}` : ""}
                  </button>
                ))}
              </div>
              <div className="sb-tabs" role="tablist" aria-label="Partes da tabela">
                {([["columns", "Colunas", table.columns.length], ["indexes", "Índices e restrições", table.indexes.length + table.foreign_keys.length],
                  ["sequences", "Sequências", usedSequences(table).length]] as const).map(([id, label, n]) => (
                  <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)}>
                    {label} <span className="muted">{n}</span>
                  </button>
                ))}
              </div>
            </div>
            {draft?.where === "table" && <div className="sb-detail-draft">{draftEditor(["table"])}</div>}
            {tab === "columns" && (
            <div className="sb-scroll"><table className="sb-table">
              <thead><tr><th>Coluna</th><th>Tipo</th><th>Nulo</th><th>Default</th></tr></thead>
              <tbody>
                {table.columns.map((c) => {
                  const open = column === c.name;
                  return (
                    <Fragment key={c.name}>
                      <tr className={`sb-row mark-${c.mark} ${open ? "on" : ""}`} onClick={() => { setColumn(open ? null : c.name); clearDraft(); }}>
                        <td><button type="button" className="linklike mono" aria-expanded={open}>{open ? "▾" : "▸"} {c.name}</button> {tag(c.mark)}</td>
                        <td className="mono">{c.type ?? "?"}</td>
                        <td>{c.primary_key ? "não · PK" : c.nullable ? "sim" : "não"}</td>
                        <td className="mono">{c.identity ? "identity" : c.default ?? "—"}</td>
                      </tr>
                      {open && (
                        <tr className="sb-col-ops"><td colSpan={4}>
                          {draft?.where !== "column" && (
                            <ColumnEdit key={`${key(table)}.${c.name}`} table={key(table)} col={c}
                              onDirty={setColDirty} onApply={(ops) => { onAdd(ops); setColumn(null); }} onCancel={() => setColumn(null)} />
                          )}
                          {draft?.where === "column" && draftEditor(["table", "column"])}
                        </td></tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table></div>
            )}
            {tab === "indexes" && (
              table.indexes.length + table.foreign_keys.length === 0 ? <p className="muted small sb-empty">Nenhum índice ou restrição. Use + Índice, + Único ou + Chave estrangeira acima.</p> : (
                <div className="sb-scroll"><table className="sb-table" aria-label="Índices e restrições">
                  <thead><tr><th>Tipo</th><th>Nome</th><th>Colunas</th></tr></thead>
                  <tbody>
                    {table.indexes.map((i) => (
                      <tr key={i.name} className={`mark-${i.mark}`}>
                        <td><span className={`badge ${i.primary ? "scope" : i.unique ? "ok" : ""}`}>{i.primary ? "chave primária" : i.unique ? "único" : "índice"}</span></td>
                        <td className="mono">{i.name} {tag(i.mark)}</td>
                        <td className="mono">{i.columns.join(", ")}</td>
                      </tr>
                    ))}
                    {table.foreign_keys.map((f) => (
                      <tr key={f.name} className={`mark-${f.mark}`}>
                        <td><span className="badge warn">chave estrangeira</span></td>
                        <td className="mono">{f.name} {tag(f.mark)}</td>
                        <td className="mono">{f.columns.join(", ")} → {f.references_table} ({f.references_columns.join(", ")})</td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              )
            )}
            {tab === "sequences" && (
              !usedSequences(table).length ? <p className="muted small sb-empty">Nenhuma coluna desta tabela usa sequência. As de {table.schema} estão no painel do meio.</p> : (
                <div className="sb-scroll"><table className="sb-table" aria-label="Sequências da tabela">
                  <thead><tr><th>Sequência</th><th>Usada por</th><th></th></tr></thead>
                  <tbody>
                    {usedSequences(table).map((u) => (
                      <tr key={u.sequence + u.column}>
                        <td className="mono">{u.sequence}</td>
                        <td className="mono">coluna {u.column}</td>
                        <td><button type="button" onClick={() => { setTableKey(null); setSequence(u.sequence); start("rename_sequence", "sequence", { sequence: u.sequence }); }}>Renomear</button></td>
                      </tr>
                    ))}
                  </tbody>
                </table></div>
              )
            )}
          </>
        )}
      </div>
    </section>
  );
}
