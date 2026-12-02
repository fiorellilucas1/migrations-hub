import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "../../api";
import { CodeEditor } from "../CodeEditor";
import type { GuidedOp, RequestCreate, RequestPreview, ScopeItem, ScopeSchema, SqlInput } from "../../types";
import { CATEGORIES, cleanOp, newOp, OPS, opDef, type OpType } from "./catalog";
import { OpEditor } from "./OpEditor";
import { SchemaBrowser } from "./SchemaBrowser";
import { effective } from "./schema";

export type FormValue = { title: string; scope: string; mode: "guided" | "sql"; input: { operations: GuidedOp[] } | SqlInput };
export const EMPTY: FormValue = { title: "", scope: "whitelabel", mode: "guided", input: { operations: [] } };

const PREVIEW_DELAY_MS = 400;
const SCOPE_RE = /^(whitelabel|client:[a-z0-9_-]+)$/;

function toBody(v: FormValue): RequestCreate {
  const input = v.mode === "sql" ? v.input as SqlInput : { operations: (v.input as { operations: GuidedOp[] }).operations.map(cleanOp) };
  return { title: v.title, scope: v.scope, mode: v.mode, input } as RequestCreate;
}

/**
 * Construtor da requisição em 3 colunas: paleta de operações (esquerda), operações em linhas que abrem para
 * editar (centro), título, escopo, problemas da geração e envio (direita). No modo SQL, o centro tem o SQL e o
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
  const [scopes, setScopes] = useState<ScopeItem[] | null>(null);
  const [schema, setSchema] = useState<{ scope: string; data: ScopeSchema | null; error: string | null } | null>(null);

  const guided = v.mode === "guided" ? (v.input as { operations: GuidedOp[] }).operations : null;
  const sql = v.mode === "sql" ? (v.input as SqlInput) : null;
  const setOps = (operations: GuidedOp[]) => setV({ ...v, input: { operations } });

  // Validação: pede ao backend a geração (POST /requests/preview) um pouco depois da última mudança e mostra
  // os erros antes de enviar. O arquivo gerado fica só no detalhe da requisição.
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

  // Escopos para o select (sem a lista, o escopo vira campo de texto) e o schema do escopo para navegar.
  useEffect(() => { api.listScopes().then((r) => setScopes(r.items)).catch(() => setScopes(null)); }, []);
  const guidedMode = v.mode === "guided";
  useEffect(() => {
    if (!guidedMode || !SCOPE_RE.test(v.scope)) return;
    let alive = true;
    api.scopeSchema(v.scope)
      .then((data) => alive && setSchema({ scope: v.scope, data, error: null }))
      .catch((e) => alive && setSchema({ scope: v.scope, data: null, error: (e as Error).message }));
    return () => { alive = false; };
  }, [v.scope, guidedMode]);
  const ready = guided && schema?.scope === v.scope && schema.data ? schema.data : null;
  // A operação em edição fica fora do schema mostrado: o editor parte do estado de antes dela.
  const eff = useMemo(() => (ready && guided ? effective(ready, guided.filter((_, i) => i !== active)) : null), [ready, guided, active]);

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

  const opList = guided && (
    <>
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
            {open && !eff && <OpEditor op={op} index={i} onChange={(o) => setOps(guided.map((x, k) => (k === i ? o : x)))} />}
          </div>
        );
      })}
    </>
  );

  const modeSwitch = !editing && (
    <div className="segmented" role="radiogroup" aria-label="Modo">
      <label className={guided ? "on" : ""}><input type="radio" name="mode" checked={!!guided} onChange={() => switchMode("guided")} /> Guiado</label>
      <label className={sql ? "on" : ""}><input type="radio" name="mode" checked={!!sql} onChange={() => switchMode("sql")} /> SQL</label>
    </div>
  );

  return (
    <form className={`builder ${sql ? "sql" : ""} ${eff ? "schema" : ""}`} onSubmit={submit}>
      {guided && !eff && (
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
        {modeSwitch}
        {guided && eff && (
          <SchemaBrowser key={v.scope} eff={eff} count={guided.length} onAdd={(ops) => { setOps([...guided, ...ops]); setActive(null); }}
            editing={active !== null && guided[active] ? { index: active, op: guided[active] } : null}
            onSave={(i, op) => { setOps(guided.map((x, k) => (k === i ? op : x))); setActive(null); }}
            onCancelEdit={() => setActive(null)} />
        )}
        {guided && !eff && (
          <>
            {schema?.scope === v.scope && schema.error && (
              <div className="alert warn small" role="status">{schema.error} Enquanto isso, monte as operações pela lista à esquerda.</div>
            )}
            <div className="row"><h2 style={{ margin: 0 }}>Operações</h2><span className="muted small">aplicadas nesta ordem, num changeset só</span></div>
            {opList}
            {!guided.length && <div className="drop-hint">Escolha uma operação na lista à esquerda.</div>}
          </>
        )}

        {sql && <SqlEditors sql={sql} onChange={(input) => setV({ ...v, input })} />}
      </section>

      <aside className="actions">
        <section className="panel">
          <label>Título<input id="title" value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} required /></label>
          {scopes ? (
            <label>Escopo<select id="scope" className="mono" value={v.scope} onChange={(e) => setV({ ...v, scope: e.target.value })}>
              {!scopes.some((s) => s.scope === v.scope) && <option value={v.scope}>{v.scope}</option>}
              {scopes.map((s) => <option key={s.scope} value={s.scope}>{s.scope}</option>)}
            </select></label>
          ) : (
            <label>Escopo<input id="scope" className="mono" value={v.scope} placeholder="whitelabel ou client:nome"
              onChange={(e) => setV({ ...v, scope: e.target.value })} required /></label>
          )}
          {eff && ready && <span className="muted small">Schema da <code>main</code> v{ready.main_version} · {ready.baseline}</span>}
        </section>
        {guided && eff && (
          <section className="panel ops-aside" aria-label="Nesta requisição">
            <span className="eyebrow">Nesta requisição · {guided.length}</span>
            {opList}
            {!guided.length && <span className="muted small">Escolha uma tabela ou coluna e uma operação. Elas aparecem aqui, na ordem em que serão aplicadas.</span>}
          </section>
        )}
        {preview && !preview.file && (
          <div className="alert warn small" aria-label="Problemas na requisição">{preview.errors.map((e, i) => <div key={i}>{e}</div>)}</div>
        )}
        {previewError && <div className="alert warn small">{previewError}</div>}
        {error && <div className="alert bad" role="alert">{error}</div>}
        <button className="primary block" type="submit" disabled={busy || (!!guided && !guided.length)}>{busy ? "Enviando…" : submitLabel}</button>
      </aside>
    </form>
  );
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
