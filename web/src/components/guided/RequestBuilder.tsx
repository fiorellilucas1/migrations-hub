import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "../../api";
import { CodeEditor } from "../CodeEditor";
import type { ColumnDef, GuidedOp, RequestCreate, RequestPreview, SqlInput } from "../../types";
import { CATEGORIES, cleanOp, newColumn, newOp, OPS, opDef, type Field, type OpType } from "./catalog";

export type FormValue = { title: string; scope: string; mode: "guided" | "sql"; input: { operations: GuidedOp[] } | SqlInput };
export const EMPTY: FormValue = { title: "", scope: "core", mode: "guided", input: { operations: [] } };

const PREVIEW_DELAY_MS = 400;

function toBody(v: FormValue): RequestCreate {
  const input = v.mode === "sql" ? v.input as SqlInput : { operations: (v.input as { operations: GuidedOp[] }).operations.map(cleanOp) };
  return { title: v.title, scope: v.scope, mode: v.mode, input } as RequestCreate;
}

/**
 * Construtor da requisição em 3 colunas: paleta de operações (esquerda), operações em linhas que abrem para
 * editar (centro), título, escopo, prévia do changeset e envio (direita). No modo SQL, o centro tem o SQL e o
 * rollback. O mesmo para criar e para corrigir (no corrigir, o modo não muda).
 */
export function RequestBuilder({ initial, editing = false, submitLabel, onSubmit }: {
  initial: FormValue;
  editing?: boolean;
  submitLabel: string;
  onSubmit: (body: RequestCreate) => Promise<void>;
}) {
  const [v, setV] = useState<FormValue>(initial);
  const [active, setActive] = useState<number | null>(null);
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<RequestPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const guided = v.mode === "guided" ? (v.input as { operations: GuidedOp[] }).operations : null;
  const sql = v.mode === "sql" ? (v.input as SqlInput) : null;
  const setOps = (operations: GuidedOp[]) => setV({ ...v, input: { operations } });

  // Prévia: pede ao backend o arquivo que a criação geraria, um pouco depois da última mudança.
  const bodyKey = useMemo(() => JSON.stringify(toBody({ ...v, title: v.title.trim() || "prévia" })), [v]);
  useEffect(() => {
    if (guided && !guided.length) { setPreview(null); setPreviewError(null); return; }
    const t = setTimeout(() => {
      api.previewRequest(JSON.parse(bodyKey))
        .then((p) => { setPreview(p); setPreviewError(null); })
        .catch((e) => { setPreview(null); setPreviewError((e as Error).message); });
    }, PREVIEW_DELAY_MS);
    return () => clearTimeout(t);
  }, [bodyKey]); // eslint-disable-line react-hooks/exhaustive-deps

  function add(type: OpType) {
    if (!guided) return;
    setOps([...guided, newOp(type)]);
    setActive(guided.length);
  }
  function move(i: number, d: -1 | 1) {
    if (!guided) return;
    const j = i + d;
    if (j < 0 || j >= guided.length) return;
    const ops = [...guided];
    [ops[i], ops[j]] = [ops[j], ops[i]];
    setOps(ops);
    if (active === i) setActive(j); else if (active === j) setActive(i);
  }
  function remove(i: number) {
    if (!guided) return;
    setOps(guided.filter((_, k) => k !== i));
    setActive(active === i ? null : active !== null && active > i ? active - 1 : active);
  }
  const switchMode = (mode: "guided" | "sql") => {
    setActive(null);
    setV({ ...v, mode, input: mode === "guided" ? { operations: [] } : { sql: "", rollback_sql: "" } });
  };

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try { await onSubmit(toBody(v)); }
    catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }

  const q = search.trim().toLowerCase();
  const matches = q ? OPS.filter((o) => o.label.toLowerCase().includes(q) || o.category.toLowerCase().includes(q) || o.type.includes(q)) : [];

  return (
    <form className={`builder ${sql ? "sql" : ""}`} onSubmit={submit}>
      {guided && (
        <aside className="panel palette" aria-label="Operações disponíveis">
          <label className="eyebrow">Adicionar operação
            <input aria-label="Buscar operação" value={search} placeholder="Buscar: índice, renomear…" onChange={(e) => setSearch(e.target.value)} />
          </label>
          {q ? (
            <div className="palette-items">
              {matches.map((o) => <button type="button" key={o.type} onClick={() => { add(o.type); setSearch(""); }}>+ {o.label}</button>)}
              {!matches.length && <p className="muted small">Nada encontrado. Operações sem rollback automático (drops, mudar tipo, views) ficam no modo SQL.</p>}
            </div>
          ) : CATEGORIES.map((c) => {
            const items = OPS.filter((o) => o.category === c);
            return (
              <details key={c} open={c === "Colunas"}>
                <summary><span className="cat">{c.toUpperCase()}</span> <span className="muted">· {items.length}</span></summary>
                <div className="palette-items">
                  {items.map((o) => <button type="button" key={o.type} onClick={() => add(o.type)}>+ {o.label}</button>)}
                </div>
              </details>
            );
          })}
        </aside>
      )}

      <section className="stack" style={{ gap: 10 }} aria-label="Conteúdo da requisição">
        {!editing && (
          <div className="segmented" role="radiogroup" aria-label="Modo">
            <label className={guided ? "on" : ""}><input type="radio" name="mode" checked={!!guided} onChange={() => switchMode("guided")} /> Guiado</label>
            <label className={sql ? "on" : ""}><input type="radio" name="mode" checked={!!sql} onChange={() => switchMode("sql")} /> SQL</label>
          </div>
        )}

        {guided && (
          <>
            <div className="row"><h2 style={{ margin: 0 }}>Operações</h2><span className="muted small">aplicadas nesta ordem, num changeset só</span></div>
            {guided.map((op, i) => {
              const def = opDef(op.type)!;
              const open = active === i;
              return (
                <div key={i} className={`panel op-card ${open ? "open" : ""}`}>
                  <div className="op-row">
                    <span className="mono muted">{i + 1}</span>
                    <button type="button" className="linklike op-summary" aria-expanded={open} onClick={() => setActive(open ? null : i)}>
                      {def.summary(op)}
                    </button>
                    <span className="row" style={{ gap: 4, marginLeft: "auto" }}>
                      <button type="button" aria-label={`Subir operação ${i + 1}`} disabled={i === 0} onClick={() => move(i, -1)}>↑</button>
                      <button type="button" aria-label={`Descer operação ${i + 1}`} disabled={i === guided.length - 1} onClick={() => move(i, 1)}>↓</button>
                      <button type="button" aria-label={`Remover operação ${i + 1}`} onClick={() => remove(i)}>✕</button>
                    </span>
                  </div>
                  {open && <OpEditor op={op} index={i} onChange={(o) => setOps(guided.map((x, k) => (k === i ? o : x)))} />}
                </div>
              );
            })}
            {!guided.length && <div className="drop-hint">Escolha uma operação na lista à esquerda.</div>}
          </>
        )}

        {sql && <SqlEditors sql={sql} onChange={(input) => setV({ ...v, input })} />}
      </section>

      <aside className="actions">
        <section className="panel">
          <label>Título<input id="title" value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} required /></label>
          <label>Escopo<input id="scope" className="mono" value={v.scope} placeholder="core ou client:nome"
            onChange={(e) => setV({ ...v, scope: e.target.value })} required /></label>
        </section>
        {error && <div className="alert bad" role="alert">{error}</div>}
        <button className="primary block" type="submit" disabled={busy || (!!guided && !guided.length)}>{busy ? "Enviando…" : submitLabel}</button>
        <section className="panel" aria-label="Prévia do changeset">
          <div className="row spread"><p className="eyebrow">Prévia do changeset</p><span className="muted small">YAML · Liquibase</span></div>
          {preview?.file && <><code className="muted small">{preview.file.file_path}</code><pre className="preview">{preview.file.content}</pre></>}
          {preview && !preview.file && (
            <div className="alert warn small">{preview.errors.map((e, i) => <div key={i}>{e}</div>)}</div>
          )}
          {previewError && <div className="alert warn small">{previewError}</div>}
          {!preview && !previewError && <p className="muted small">{guided && !guided.length ? "Adicione uma operação para ver a prévia." : "Gerando…"}</p>}
        </section>
      </aside>
    </form>
  );
}

function OpEditor({ op, index, onChange }: { op: GuidedOp; index: number; onChange: (o: GuidedOp) => void }) {
  const n = index + 1;
  if (op.type === "create_table" || op.type === "add_column") {
    const columns = op.type === "create_table" ? op.columns : [op.column];
    const setColumns = (cs: ColumnDef[]) => onChange(op.type === "create_table" ? { ...op, columns: cs } : { ...op, column: cs[0] });
    const setCol = (i: number, patch: Partial<ColumnDef>) => setColumns(columns.map((c, j) => (j === i ? { ...c, ...patch } : c)));
    return (
      <div className="stack">
        <label>Tabela (schema.tabela)
          <input aria-label={`Tabela da operação ${n}`} value={op.table} placeholder="iam.member" onChange={(e) => onChange({ ...op, table: e.target.value })} />
        </label>
        {columns.map((c, i) => (
          <div className="cols" key={i}>
            <label>Coluna<input aria-label="Nome da coluna" value={c.name} onChange={(e) => setCol(i, { name: e.target.value })} /></label>
            <label>Tipo<input aria-label="Tipo da coluna" value={c.data_type} placeholder="varchar(255)" onChange={(e) => setCol(i, { data_type: e.target.value })} /></label>
            <label className="inline"><input type="checkbox" checked={c.nullable} onChange={(e) => setCol(i, { nullable: e.target.checked })} /> nulo</label>
            <label>Default<input aria-label="Default da coluna" value={c.default ?? ""} placeholder="'texto', 0, now()" onChange={(e) => setCol(i, { default: e.target.value || null })} /></label>
            {op.type === "create_table" ? <label className="inline"><input type="checkbox" checked={c.primary_key} onChange={(e) => setCol(i, { primary_key: e.target.checked })} /> PK</label> : <span />}
            {op.type === "create_table" && columns.length > 1
              ? <button type="button" aria-label={`Remover coluna ${c.name || i + 1}`} onClick={() => setColumns(columns.filter((_, j) => j !== i))}>×</button>
              : <span />}
          </div>
        ))}
        {op.type === "create_table" && <div><button type="button" onClick={() => setColumns([...columns, newColumn()])}>+ Coluna</button></div>}
      </div>
    );
  }
  const def = opDef(op.type)!;
  const o = op as any;
  const set = (key: string, value: unknown) => onChange({ ...o, [key]: value });
  return (
    <div className="field-grid">
      {def.fields.map((f) => <FieldInput key={f.key} f={f} n={n} value={o[f.key]} set={(x) => set(f.key, x)}
        placeholder={f.key === "name" && def.suggestName ? def.suggestName(o) : f.placeholder} />)}
      {def.suggestName && <span className="muted small" style={{ gridColumn: "1 / -1" }}>Nome em branco usa a sugestão (o rollback automático precisa do nome).</span>}
    </div>
  );
}

function FieldInput({ f, n, value, set, placeholder }: { f: Field; n: number; value: any; set: (v: unknown) => void; placeholder?: string }) {
  const aria = f.key === "table" ? `Tabela da operação ${n}` : `${f.label} da operação ${n}`;
  if (f.kind === "bool") return <label className="inline"><input type="checkbox" aria-label={aria} checked={!!value} onChange={(e) => set(e.target.checked)} /> {f.label}</label>;
  if (f.kind === "int") return (
    <label>{f.label}<input type="number" aria-label={aria} value={value ?? ""} onChange={(e) => set(e.target.value === "" ? null : Number(e.target.value))} /></label>
  );
  if (f.kind === "columns") return (
    <label>{f.label}<input aria-label={aria} className="mono" value={(value ?? []).join(", ")} placeholder={placeholder}
      onChange={(e) => set(e.target.value.split(",").map((s) => s.trimStart()))} /></label>
  );
  return <label>{f.label}<input aria-label={aria} className={f.kind === "default" ? "" : "mono"} value={value ?? ""} placeholder={placeholder}
    onChange={(e) => set(e.target.value)} /></label>;
}

/** Modo SQL: um editor grande com abas SQL e Rollback; "Lado a lado" mostra os dois juntos para revisar. */
function SqlEditors({ sql, onChange }: { sql: SqlInput; onChange: (s: SqlInput) => void }) {
  const [tab, setTab] = useState<"sql" | "rollback">("sql");
  const [split, setSplit] = useState(false);
  const count = (t: string) => (t ? t.split("\n").length : 0);
  const editors = {
    sql: <CodeEditor label="SQL" value={sql.sql} placeholder="O SQL da migration" onChange={(x) => onChange({ ...sql, sql: x })} />,
    rollback: <CodeEditor label="Rollback (SQL que desfaz)" value={sql.rollback_sql} placeholder="O SQL que desfaz a migration"
      onChange={(x) => onChange({ ...sql, rollback_sql: x })} />,
  };
  return (
    <section className="panel sql-editors">
      <div className="tabs" role="tablist" aria-label="SQL e rollback">
        {split ? <span className="split-title">SQL e rollback, lado a lado</span> : (["sql", "rollback"] as const).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>
            {t === "sql" ? "SQL" : "Rollback"} <span className="muted small mono">{count(t === "sql" ? sql.sql : sql.rollback_sql)}</span>
          </button>
        ))}
        <button type="button" className="split-toggle" aria-pressed={split} onClick={() => setSplit(!split)}>
          {split ? "Uma aba por vez" : "Lado a lado"}
        </button>
      </div>
      {split
        ? <div className="sql-split"><div><p className="eyebrow">SQL</p>{editors.sql}</div><div><p className="eyebrow">Rollback</p>{editors.rollback}</div></div>
        : editors[tab]}
    </section>
  );
}
