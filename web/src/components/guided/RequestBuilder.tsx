import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { api } from "../../api";
import { CodeEditor } from "../CodeEditor";
import { formatSql } from "../../sqlFormat";
import { suggestName, type Standard } from "../../standards";
import { StandardsPanel, StandardsSummary } from "../StandardsPanel";
import type { GuidedOp, RequestCreate, RequestJira, RequestPreview, ScopeItem, ScopeSchema, SqlInput, StandardsReview, TargetDatabase } from "../../types";
import { JiraField } from "../jira/JiraField";
import { useJiraStatus } from "../jira/JiraBits";
import { cleanOp, opDef } from "./catalog";
import { OpEditor } from "./OpEditor";
import { SchemaBrowser } from "./SchemaBrowser";
import { describeScope, SCOPE_RE } from "../../scope";
import { ScopePicker } from "./ScopePicker";
import { effective } from "./schema";

export type FormValue = {
  title: string; scope: string; mode: "guided" | "sql"; input: { operations: GuidedOp[] } | SqlInput;
  jira: RequestJira | null;  // a demanda do Jira vinculada (obrigatória com o Jira ligado no hub)
};
/** Uma requisição já preenchida, mandada por outra tela no `state` da navegação para /requests/new. */
export type Prefill = { title: string; scope: string; sql: string; rollback_sql: string };
export const EMPTY: FormValue = { title: "", scope: "whitelabel", mode: "guided", input: { operations: [] }, jira: null };

const PREVIEW_DELAY_MS = 400;
const SCHEMA_RETRY_MS = 3000;

/** Rascunho da requisição nova no navegador (localStorage: cookie não cabe um SQL grande), por pessoa. */
export const draftKey = (userId: number) => `hub:rascunho-requisicao:${userId}`;
export function loadDraft(key: string | undefined): FormValue | null {
  if (!key) return null;
  try {
    const d = JSON.parse(localStorage.getItem(key) ?? "null");
    return d && typeof d === "object" && (d.mode === "guided" || d.mode === "sql") && d.input ? { ...EMPTY, ...d } : null;
  } catch { return null; }
}
const isBlank = (v: FormValue) => !v.title.trim() && !v.jira && (v.mode === "sql"
  ? !(v.input as SqlInput).sql.trim() && !(v.input as SqlInput).rollback_sql.trim()
  : !(v.input as { operations: GuidedOp[] }).operations.length);

/** Separa os erros da geração: os de uma operação ("operação 1 (create_table): ...") vão para o cartão dela. */
export function splitErrors(errors: string[], count: number) {
  const byOp = new Map<number, string[]>();
  const rest: string[] = [];
  for (const e of errors) {
    const m = /^operação (\d+) \([a-z_]+\): ([\s\S]+)$/.exec(e);
    const i = m ? Number(m[1]) - 1 : -1;
    if (m && i < count) byOp.set(i, [...(byOp.get(i) ?? []), m[2]]);
    else rest.push(e);
  }
  return { byOp, rest };
}

const NO_RULES: Standard[] = [];
function toBody(v: FormValue, rules: Standard[] = NO_RULES): RequestCreate {
  const input = v.mode === "sql" ? v.input as SqlInput : { operations: (v.input as { operations: GuidedOp[] }).operations.map((op) => cleanOp(op, (o) => suggestName(o, rules))) };
  const body = { title: v.title, scope: v.scope, mode: v.mode, input } as RequestCreate;
  return v.jira ? { ...body, jira_issue: v.jira.key } : body;
}

/**
 * Construtor da requisição em 3 colunas: paleta de operações (esquerda), operações em linhas que abrem para
 * editar (centro), título, escopo, problemas da geração e envio (direita). No modo SQL, o centro tem o SQL e o
 * rollback. O mesmo para criar e para corrigir (no corrigir, o modo não muda).
 */
export function RequestBuilder({ initial, editing = false, submitLabel, onSubmit, draft }: {
  initial: FormValue;
  editing?: boolean;
  draft?: string;  // chave do rascunho: o que foi preenchido sobrevive a trocar de tela (só na requisição nova)
  submitLabel: string;
  onSubmit: (body: RequestCreate, jira: RequestJira | null) => Promise<void>;
}) {
  const [v, setV] = useState<FormValue>(() => loadDraft(draft) ?? initial);
  const [restored] = useState(() => !!loadDraft(draft) && !isBlank(loadDraft(draft)!));
  useEffect(() => {
    if (!draft) return;
    try { if (isBlank(v)) localStorage.removeItem(draft); else localStorage.setItem(draft, JSON.stringify(v)); } catch { /* cheio ou bloqueado */ }
  }, [v, draft]);
  const discardDraft = () => { setActive(null); setError(null); stash.current = {}; setV(initial); };
  // O que foi escrito no outro modo: trocar de Guiado para SQL e voltar não apaga nada.
  const stash = useRef<Partial<Record<"guided" | "sql", FormValue["input"]>>>({});
  // Operação aberta no navegador do schema que ainda não foi para a requisição: enviar agora a deixaria para trás.
  const [unsaved, setUnsaved] = useState(false);
  const [warnUnsaved, setWarnUnsaved] = useState(false);
  useEffect(() => { if (!unsaved) setWarnUnsaved(false); }, [unsaved]);
  const [active, setActive] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<RequestPreview | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [scopes, setScopes] = useState<ScopeItem[] | null>(null);
  const [schema, setSchema] = useState<{ scope: string; data: ScopeSchema | null; error: string | null } | null>(null);

  const jira = useJiraStatus();
  const needsJira = !!jira.status?.required && !v.jira;
  const guided = v.mode === "guided" ? (v.input as { operations: GuidedOp[] }).operations : null;
  const sql = v.mode === "sql" ? (v.input as SqlInput) : null;
  const setOps = (operations: GuidedOp[]) => setV({ ...v, input: { operations } });

  // Validação: pede ao backend a geração (POST /requests/preview) um pouco depois da última mudança e mostra
  // os erros antes de enviar. O arquivo gerado fica só no detalhe da requisição.
  // A demanda do Jira não entra na prévia: não muda o arquivo gerado.
  // As regras ligadas chegam com a conferência e ficam: trocar de modo ou uma falha não muda os nomes sugeridos.
  const [rules, setRules] = useState<Standard[]>(NO_RULES);
  const [review, setReview] = useState<StandardsReview | null>(null);
  const bodyKey = useMemo(() => JSON.stringify(toBody({ ...v, title: v.title.trim() || "prévia", jira: null }, rules)), [v, rules]);
  const reviewKey = useMemo(() => {
    const { input } = JSON.parse(bodyKey);
    return JSON.stringify(v.mode === "sql" ? { sql: input.sql } : { operations: input.operations });
  }, [bodyKey, v.mode]);
  useEffect(() => {
    let alive = true;
    const t = setTimeout(() => {
      api.reviewStandards(JSON.parse(reviewKey))
        .then((r) => {
          if (!alive) return;
          setReview(r);
          // Mesmas regras, mesma lista: sem isso cada resposta mudaria os nomes "de novo" e pediria outra.
          const plain = r.rules.map((x) => ({ ...x, checked: 0 }));
          setRules((cur) => (JSON.stringify(cur) === JSON.stringify(plain) ? cur : plain));
        })
        .catch(() => { if (alive) setReview(null); });  // é só uma ajuda: sem ela o envio e o check seguem iguais
    }, PREVIEW_DELAY_MS);
    return () => { alive = false; clearTimeout(t); };
  }, [reviewKey]);
  useEffect(() => {
    // Nada para validar ainda (sem operação, ou SQL/rollback em branco): sem aviso. O vazio só é cobrado no envio.
    if ((guided && !guided.length) || (sql && (!sql.sql.trim() || !sql.rollback_sql.trim()))) {
      setPreview(null); setPreviewError(null); return;
    }
    let alive = true;  // a resposta de uma prévia que já foi trocada por outra é descartada
    const t = setTimeout(() => {
      api.previewRequest(JSON.parse(bodyKey))
        .then((p) => { if (alive) { setPreview(p); setPreviewError(null); } })
        .catch((e) => { if (!alive) return; setPreview(null); setPreviewError((e as Error).message); });
    }, PREVIEW_DELAY_MS);
    return () => { alive = false; clearTimeout(t); };
  }, [bodyKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // Escopos para o select (sem a lista, o escopo vira campo de texto) e o schema do escopo para navegar.
  useEffect(() => { api.listScopes().then((r) => setScopes(r.items)).catch(() => setScopes(null)); }, []);
  // Os bancos ativos, para o seletor dizer quantos cada escopo cobre.
  const [targets, setTargets] = useState<TargetDatabase[] | null>(null);
  useEffect(() => { api.listTargets().then((r) => setTargets(r.items)).catch(() => setTargets(null)); }, []);
  const guidedMode = v.mode === "guided";
  // Schema ainda não lido (ou erro): tenta de novo sozinho até abrir.
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!guidedMode || !SCOPE_RE.test(v.scope)) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    api.scopeSchema(v.scope)
      .then((data) => alive && setSchema({ scope: v.scope, data, error: null }))
      .catch((e) => {
        if (!alive) return;
        setSchema({ scope: v.scope, data: null, error: (e as Error).message });
        timer = setTimeout(() => setRetry((n) => n + 1), SCHEMA_RETRY_MS);
      });
    return () => { alive = false; if (timer) clearTimeout(timer); };
  }, [v.scope, guidedMode, retry]);
  const ready = guided && schema?.scope === v.scope && schema.data ? schema.data : null;
  // A operação em edição fica fora do schema mostrado: o editor parte do estado de antes dela.
  const eff = useMemo(() => (ready && guided ? effective(ready, guided.filter((_, i) => i !== active)) : null), [ready, guided, active]);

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
    setError(null);
    stash.current[v.mode] = v.input;
    setV({ ...v, mode, input: stash.current[mode] ?? (mode === "guided" ? { operations: [] } : { sql: "", rollback_sql: "" }) });
  };

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (guided && unsaved) { setWarnUnsaved(true); return; }
    if (sql) {
      const missing = [!sql.sql.trim() && "o SQL", !sql.rollback_sql.trim() && "o rollback"].filter(Boolean);
      if (missing.length) { setError(`Falta ${missing.join(" e ")} da migration.`); return; }
    }
    setBusy(true);
    setError(null);
    try {
      await onSubmit(toBody(v, rules), v.jira);
      if (draft) { try { localStorage.removeItem(draft); } catch { /* bloqueado */ } }
    }
    catch (err) { setError((err as Error).message); }
    finally { setBusy(false); }
  }


  // Com erro de geração a requisição nasceria falhada: não deixa enviar, e os padrões do time esperam a correção.
  const problems = splitErrors(preview && !preview.file ? preview.errors : [], guided?.length ?? 0);
  const broken = !!preview && !preview.file;

  const opList = guided && (
    <>
      {guided.map((op, i) => {
        const def = opDef(op.type)!;
        const open = active === i;
        const wrong = problems.byOp.get(i) ?? [];
        // O nome que nem gera já tem o erro dele: repetir o aviso do padrão só confunde.
        const found = wrong.length ? [] : review?.findings.filter((f) => f.index === i) ?? [];
        const named = opDef(op.type)?.suggestName ? suggestName(cleanOp({ ...op, name: "" } as GuidedOp), rules) : "";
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
            {wrong.length > 0 && (
              <div className="std-op" role="alert">
                {wrong.map((e, k) => <div key={k} className="std-note error"><span><span className="badge bad">erro</span> {e}</span></div>)}
              </div>
            )}
            {!open && found.length > 0 && (
              <div className="std-op">
                {found.map((f, k) => (
                  <div key={k} className={`std-note ${f.level}`}>
                    <span><span className={`badge ${f.level === "error" ? "bad" : "warn"}`}>{f.level === "error" ? "erro" : "aviso"}</span> {f.message}</span>
                  </div>
                ))}
                {named && named !== (op as { name?: string }).name && (
                  <button type="button" onClick={() => setOps(guided.map((x, k) => (k === i ? { ...x, name: "" } as GuidedOp : x)))}>Usar {named}</button>
                )}
              </div>
            )}
            {open && !eff && <OpEditor op={op} index={i} standards={rules} onChange={(o) => setOps(guided.map((x, k) => (k === i ? o : x)))} />}
          </div>
        );
      })}
    </>
  );

  // Enter num campo do schema (nome da coluna, busca) enviava o formulário inteiro, sem a operação que estava aberta.
  const keepEnter = (e: KeyboardEvent) => {
    if (e.key === "Enter" && e.target instanceof HTMLInputElement) e.preventDefault();
  };

  const modeSwitch = !editing && (
    <div className="segmented" role="radiogroup" aria-label="Modo">
      <label className={guided ? "on" : ""}><input type="radio" name="mode" checked={!!guided} onChange={() => switchMode("guided")} /> Guiado</label>
      <label className={sql ? "on" : ""}><input type="radio" name="mode" checked={!!sql} onChange={() => switchMode("sql")} /> SQL</label>
    </div>
  );

  return (
    <form className={`builder ${sql ? "sql" : ""}`} onSubmit={submit}>
      <section className="stack" style={{ gap: 10 }} aria-label="Conteúdo da requisição" onKeyDown={keepEnter}>
        {modeSwitch}
        {guided && eff && (
          <SchemaBrowser key={v.scope} eff={eff} count={guided.length} onAdd={(ops) => { setOps([...guided, ...ops]); setActive(null); }}
            editing={active !== null && guided[active] ? { index: active, op: guided[active] } : null}
            onSave={(i, op) => { setOps(guided.map((x, k) => (k === i ? op : x))); setActive(null); }}
            onCancelEdit={() => setActive(null)} onPending={setUnsaved} standards={rules} />
        )}
        {guided && !eff && (
          <section className="panel schema-wait" role="status" aria-label="Lendo o schema">
            <span className="spinner" aria-hidden="true" />
            {!SCOPE_RE.test(v.scope) ? <span>Escolha o escopo para ver o schema.</span>
              : schema?.scope === v.scope && schema.error && !schema.error.includes("ainda não foi lido") ? (
                <span>Não deu para carregar o schema de <code>{v.scope}</code>: {schema.error} Tentando de novo…</span>
              ) : schema?.scope === v.scope && schema.error ? (
                <span>
                  O schema de <code>{v.scope}</code> ainda está sendo lido: a v0 do escopo mais as versões que valem
                  para ele. O hub relê quando entra uma v0 ou uma versão nova; leva alguns segundos. Sem a v0 do escopo
                  (Gestão → Bancos), o hub usa a baseline padrão. A tela abre sozinha quando ficar pronto. Enquanto isso,
                  dá para usar o modo SQL.
                </span>
              ) : <span>Carregando o schema de <code>{v.scope}</code>…</span>}
          </section>
        )}

        {sql && <SqlEditors sql={sql} onChange={(input) => { setV({ ...v, input }); setError(null); }} />}
      </section>

      <aside className="actions">
        <section className="panel">
          <label>Título<input id="title" value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} required /></label>
          {scopes ? (
            <ScopePicker value={v.scope} scopes={scopes} targets={targets} onChange={(scope) => setV({ ...v, scope })} />
          ) : (
            <label>Escopo<input id="scope" className="mono" value={v.scope} placeholder="whitelabel ou o cliente (ex.: flamengo)"
              onChange={(e) => setV({ ...v, scope: e.target.value })} required /></label>
          )}
          {!scopes && SCOPE_RE.test(v.scope) && <span className="muted small">Vale para {describeScope(v.scope)}.</span>}
          {eff && ready && (
            <span className="muted small" title={ready.baseline}>
              Schema da <code>main</code> v{ready.main_version} · v0 {ready.baseline}
            </span>
          )}
          <JiraField value={v.jira} onChange={(jira) => setV({ ...v, jira })} status={jira.status} reloadStatus={jira.reload} />
        </section>
        {guided && eff && (
          <section className="panel ops-aside" aria-label="Nesta requisição">
            <span className="eyebrow">Nesta requisição · {guided.length}</span>
            {opList}
            {!guided.length && <span className="muted small">Escolha uma tabela ou coluna e uma operação. Elas aparecem aqui, na ordem em que serão aplicadas.</span>}
          </section>
        )}
        {sql && review && review.rules.length > 0 && <StandardsPanel review={review} />}
        {broken && (
          <div className="alert bad small" role="group" aria-label="Problemas na requisição">
            {problems.rest.map((e, i) => <div key={i}>{e}</div>)}
            {problems.byOp.size > 0 && (
              <div>{problems.byOp.size === 1 ? `Corrija a operação ${[...problems.byOp.keys()][0] + 1} para enviar.`
                : `Corrija as operações ${[...problems.byOp.keys()].map((i) => i + 1).join(", ")} para enviar.`}</div>
            )}
          </div>
        )}
        {previewError && <div className="alert warn small">{previewError}</div>}
        {warnUnsaved && (
          <div className="alert warn" role="alert">A operação aberta no schema ainda não foi adicionada. Adicione à requisição ou cancele antes de enviar.</div>
        )}
        {error && <div className="alert bad" role="alert">{error}</div>}
        {!broken && review && review.rules.length > 0 && (sql ? !!sql.sql.trim() : !!guided?.length) && (
          <StandardsSummary review={review} later={guided ? review.rules.filter((r) => r.later && (r.target === "table" || r.target === "any")).length : 0} />
        )}
        {needsJira && <span className="muted small">Vincule a demanda do Jira para enviar.</span>}
        {draft && !isBlank(v) && (
          <span className="muted small">
            {restored ? "Rascunho recuperado" : "Rascunho guardado"} neste navegador.{" "}
            <button type="button" className="linklike" onClick={discardDraft}>Limpar</button>
          </span>
        )}
        <button className="primary block" type="submit" disabled={busy || broken || (!!guided && !guided.length) || needsJira}>{busy ? "Enviando…" : submitLabel}</button>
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
        <button type="button" className="format-sql" title="Identa o SQL e o rollback, sem mudar o que eles fazem"
          onClick={() => onChange({ ...sql, sql: formatSql(sql.sql), rollback_sql: formatSql(sql.rollback_sql) })}>Formatar</button>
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
