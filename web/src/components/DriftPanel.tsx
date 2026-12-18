import { type ReactNode, useCallback, useEffect, useState } from "react";
import { SkeletonRows } from "./Skeleton";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { highlightSql, SqlBlock } from "./Code";
import { fmtTime } from "./CheckRunView";
import { HoldButton } from "./HoldButton";
import { useSession } from "../session";
import type { DriftCheck, DriftCheckSummary, DriftColor, DriftFix, DriftItem } from "../types";

const POLL_MS = 3000;

export const DRIFT_LABEL: Record<DriftColor, string> = { ok: "sem drift", yellow: "drift: desfazer testado", red: "drift: DBA analisa" };
export const DRIFT_TONE: Record<DriftColor, string> = { ok: "ok", yellow: "warn", red: "bad" };

export function DriftBadge({ color, status }: { color: DriftColor | null | undefined; status?: string | null }) {
  if (status === "queued" || status === "running") return <span className="badge run">comparando…</span>;
  if (status === "skipped") return <span className="badge">sem v0</span>;
  if (!color) return <span className="muted small">{status === "error" ? "erro na comparação" : "não comparado"}</span>;
  return <span className={`badge ${DRIFT_TONE[color]}`}>{DRIFT_LABEL[color]}</span>;
}

const NOUN: Record<string, [string, string]> = {
  TABLE: ["tabela", "tabelas"], INDEX: ["índice", "índices"], CONSTRAINT: ["restrição", "restrições"],
  "FK CONSTRAINT": ["chave estrangeira", "chaves estrangeiras"], VIEW: ["view", "views"],
  "MATERIALIZED VIEW": ["view materializada", "views materializadas"], FUNCTION: ["função", "funções"],
  PROCEDURE: ["procedure", "procedures"], SEQUENCE: ["sequência", "sequências"], TRIGGER: ["trigger", "triggers"],
  SCHEMA: ["schema", "schemas"], TYPE: ["tipo", "tipos"], DEFAULT: ["default", "defaults"],
};
const noun = (type: string, n: number) => (NOUN[type] ?? [type.toLowerCase(), type.toLowerCase()])[n === 1 ? 0 : 1];

const ID = String.raw`("(?:[^"]|"")+"|[\w$.]+(?:\."(?:[^"]|"")+")?)`;
const RULES: [RegExp, (m: RegExpMatchArray) => string][] = [
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} RENAME COLUMN ${ID} TO ${ID}`, "i"), (m) => `renomear a coluna ${m[1]}.${m[2]} para ${m[3]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} RENAME TO ${ID}`, "i"), (m) => `renomear a tabela ${m[1]} para ${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} DROP COLUMN (?:IF EXISTS )?${ID}`, "i"), (m) => `apagar a coluna ${m[1]}.${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} ADD COLUMN (?:IF NOT EXISTS )?${ID}`, "i"), (m) => `criar a coluna ${m[1]}.${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} ALTER COLUMN ${ID} (?:SET DATA )?TYPE`, "i"), (m) => `mudar o tipo da coluna ${m[1]}.${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} ALTER COLUMN ${ID} SET NOT NULL`, "i"), (m) => `tornar obrigatória a coluna ${m[1]}.${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} ALTER COLUMN ${ID} DROP NOT NULL`, "i"), (m) => `tornar opcional a coluna ${m[1]}.${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} ALTER COLUMN ${ID} (?:SET|DROP) DEFAULT`, "i"), (m) => `mudar o default da coluna ${m[1]}.${m[2]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} DROP CONSTRAINT (?:IF EXISTS )?${ID}`, "i"), (m) => `apagar a restrição ${m[2]} de ${m[1]}`],
  [new RegExp(String.raw`^ALTER TABLE (?:ONLY )?${ID} ADD CONSTRAINT ${ID}`, "i"), (m) => `criar a restrição ${m[2]} em ${m[1]}`],
  [new RegExp(String.raw`^DROP INDEX (?:CONCURRENTLY )?(?:IF EXISTS )?${ID}`, "i"), (m) => `apagar o índice ${m[1]}`],
  [new RegExp(String.raw`^CREATE (?:UNIQUE )?INDEX (?:CONCURRENTLY )?(?:IF NOT EXISTS )?${ID}`, "i"), (m) => `criar o índice ${m[1]}`],
  [new RegExp(String.raw`^DROP (TABLE|VIEW|MATERIALIZED VIEW|FUNCTION|PROCEDURE|SEQUENCE|TRIGGER|SCHEMA|TYPE) (?:IF EXISTS )?${ID}`, "i"),
    (m) => `apagar ${noun(m[1].toUpperCase(), 1)} ${m[2]}`],
  [new RegExp(String.raw`^CREATE (?:OR REPLACE )?(TABLE|VIEW|MATERIALIZED VIEW|FUNCTION|PROCEDURE|SEQUENCE|TRIGGER|SCHEMA|TYPE) (?:IF NOT EXISTS )?${ID}`, "i"),
    (m) => `criar ${noun(m[1].toUpperCase(), 1)} ${m[2]}`],
];

/** O que um SQL faz, comando a comando, em português ("apagar a coluna cms.evento.x"). */
export function sqlActions(sql: string | null | undefined): string[] {
  if (!sql) return [];
  const body = sql.split("\n").filter((l) => !l.trim().startsWith("--")).join("\n");
  return body.split(/;\s*(?:\n|$)/).map((st) => st.trim().replace(/\s+/g, " ")).filter(Boolean).map((st) => {
    for (const [re, say] of RULES) { const m = st.match(re); if (m) return say(m); }
    return st.split(" ").slice(0, 3).join(" ").toLowerCase();
  });
}
const actionTone = (a: string) => (a.startsWith("apagar") ? "bad" : a.startsWith("criar") ? "ok" : "warn");

type Change = { tag: string; tone: "bad" | "ok" | "warn"; text: string; item: DriftItem };

const firstLine = (ddl: string | null) => (ddl ?? "").split("\n").find((l) => l.trim())?.trim() ?? "";
const norm = (l: string) => l.trim().replace(/,$/, "");

/**
 * As mudanças de um objeto, uma por linha: o que existe só no banco (sai ao desfazer, vermelho) e o que falta nele
 * (volta ao desfazer, verde), pelas linhas do DDL que não existem do outro lado.
 */
export function itemChanges(it: DriftItem): Change[] {
  const extra = (text: string): Change => ({ tag: "a mais no banco", tone: "bad", text, item: it });
  const missing = (text: string): Change => ({ tag: "falta no banco", tone: "ok", text, item: it });
  if (it.kind === "renamed") return it.renamed.map((r) => ({ tag: "renomeada no banco", tone: "warn", text: r, item: it }));
  if (!it.expected_ddl) return [extra(firstLine(it.photo_ddl))];
  if (!it.photo_ddl) return [missing(firstLine(it.expected_ddl))];
  const photo = it.photo_ddl.split("\n"), expected = it.expected_ddl.split("\n");
  const inPhoto = new Set(photo.map(norm)), inExpected = new Set(expected.map(norm));
  const out = [
    ...photo.filter((l) => l.trim() && !inExpected.has(norm(l))).map((l) => extra(norm(l))),
    ...expected.filter((l) => l.trim() && !inPhoto.has(norm(l))).map((l) => missing(norm(l))),
  ];
  return out.length ? out : [{ tag: "diferente", tone: "warn", text: it.object_key, item: it }];
}

/**
 * Aba Drift do banco, em duas colunas: à esquerda o que está diferente do esperado (v0 + versões aplicadas), uma
 * mudança por linha; à direita a decisão (desfazer no banco ou não) ou, no vermelho, por que um DBA precisa olhar.
 */
export function DriftPanel({ targetId, canRequest, onLatest }:
  { targetId: number; canRequest: boolean; onLatest?: (d: DriftCheck | null) => void }) {
  const [latest, setLatest] = useState<DriftCheck | null>(null);
  const [history, setHistory] = useState<DriftCheckSummary[]>([]);
  const [fix, setFix] = useState<DriftFix | null>(null);
  const [kept, setKept] = useState<{ id: number; title: string } | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [tries, setTries] = useState(0);  // muda a cada resposta: uma falha passageira não para a atualização sozinha
  const load = useCallback(() => api.getDrift(targetId)
    .then((r) => { setError(null); setLatest(r.latest); setHistory(r.history); setFix(r.fix); setKept(r.keep_request); setLoaded(true); })
    .catch((e) => setError(e.message)).finally(() => setTries((n) => n + 1)), [targetId]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (loaded) onLatest?.(latest); }, [latest, loaded, onLatest]);
  const busy = latest?.status === "queued" || latest?.status === "running";
  const fixBusy = fix?.status === "approved" || fix?.status === "running";
  useEffect(() => {
    if (!busy && !fixBusy) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [busy, fixBusy, latest, fix, load, tries]);

  async function request() {
    setError(null);
    try { setLatest(await api.requestDrift(targetId)); await load(); }
    catch (e) { setError((e as Error).message); }
  }

  const red = latest?.color === "red";
  const drifted = latest?.status === "done" && !!latest.items?.length;
  const keep = drifted ? <KeepDrift targetId={targetId} /> : null;
  const aside = kept ? <KeptPanel request={kept} />
    : fix ? <DecisionPanel fix={fix} onDecided={load} keep={fix.status === "awaiting_dba" ? keep : null} />
    : red && latest ? <RedPanel reasons={latest.reasons ?? []} keep={keep} /> : null;
  return (
    <section className={`drift-layout ${aside ? "with-aside" : ""}`} aria-label="Drift">
      <div className="panel stack">
        <div className="row">
          <h2 style={{ margin: 0 }}>{latest?.items?.length ? "O que está diferente" : "Drift"}</h2>
          {canRequest && (
            <button type="button" className="outline" onClick={request} disabled={busy} style={{ marginLeft: "auto" }}>
              Verificar agora
            </button>
          )}
        </div>
        {latest && <span className="muted small" style={{ marginTop: -6 }}>{meta(latest)}</span>}
        {error && <div className="alert bad">{error}</div>}
        {!loaded && !error && <SkeletonRows rows={4} />}
        {loaded && !latest && <p className="muted">Este banco ainda não foi comparado.</p>}
        {latest && <DriftResult d={latest} withFix={!!fix} />}
        {history.length > 1 && (
          <details>
            <summary>Histórico <span className="muted">({history.length})</span></summary>
            <table style={{ marginTop: 8 }}>
              <thead><tr><th>#</th><th>Quando</th><th>Resultado</th><th>Diferenças</th></tr></thead>
              <tbody>
                {history.map((h) => (
                  <tr key={h.id}>
                    <td className="mono">{h.id}</td>
                    <td className="small">{fmtTime(h.finished_at ?? h.created_at)}</td>
                    <td><DriftBadge color={h.color} status={h.status} /></td>
                    <td className="num">{h.item_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        )}
      </div>
      {aside}
    </section>
  );
}

function meta(d: DriftCheck) {
  const when = fmtTime(d.finished_at ?? d.started_at ?? d.created_at);
  const who = d.requested_by ? `pedida por ${d.requested_by.github_login}` : "comparação diária";
  const versions = d.expected_releases ?? [];
  const expected = d.status === "done"
    ? ` · esperado v0 + ${versions.length ? versions.join(", ") : "nenhuma versão"}` : "";
  return `#${d.id} · ${who} · ${when}${expected}`;
}

function DriftResult({ d, withFix }: { d: DriftCheck; withFix: boolean }) {
  const items = d.items ?? [];
  const changes = items.flatMap(itemChanges);
  return (
    <>
      {d.status === "queued" && <p className="muted">Na fila: o deployer compara quando não há deploy neste banco.</p>}
      {d.status === "running" && <p className="muted">Comparando…</p>}
      {d.status === "error" && <div className="alert bad">A comparação não terminou (erro do hub). Veja o log.</div>}
      {d.status === "skipped" && <div className="alert warn">Não comparado: {(d.reasons ?? []).join(" ")}</div>}
      {d.color === "ok" && <div className="alert ok">O schema do banco é o esperado.</div>}
      {changes.length > 0 && (
        <ul className="drift-changes" aria-label="Diferenças">
          {changes.map((c, i) => (
            <li key={i} className="drift-change">
              <span className={`badge ${c.tone}`}>{c.tag}</span>
              <code className="drift-change-text" title={c.text}>{c.text}</code>
              <span className="small muted">{noun(c.item.object_type, 1)} {c.item.object_key}</span>
            </li>
          ))}
        </ul>
      )}
      {items.length > 0 && (
        <details>
          <summary>DDL completo</summary>
          <div className="stack" style={{ marginTop: 8 }}>
            {items.map((it, i) => (
              <div key={i} className="stack" style={{ gap: 4 }}>
                <span className="small"><strong className="mono">{it.object_key}</strong></span>
                <div className="drift-cols">
                  <div><p className="eyebrow">No banco agora</p><DdlLines ddl={it.photo_ddl} other={it.expected_ddl} mark="del" /></div>
                  <div><p className="eyebrow">Esperado</p><DdlLines ddl={it.expected_ddl} other={it.photo_ddl} mark="add" /></div>
                </div>
              </div>
            ))}
          </div>
        </details>
      )}
      {d.script_sql && !withFix && (
        <details>
          <summary>SQL que desfaz o drift</summary>
          <SqlBlock sql={d.script_sql} />
        </details>
      )}
      {d.log && (
        <details>
          <summary>Log</summary>
          <pre style={{ whiteSpace: "pre-wrap" }}>{d.log}</pre>
        </details>
      )}
    </>
  );
}

/** DDL com as linhas que não existem do outro lado marcadas (sai em vermelho, entra em verde). */
function DdlLines({ ddl, other, mark }: { ddl: string | null; other: string | null; mark: "del" | "add" }) {
  if (!ddl) return <pre className="drift-ddl muted">(não existe)</pre>;
  const seen = new Set((other ?? "").split("\n").map(norm));
  return (
    <pre className="drift-ddl">
      {ddl.split("\n").map((l, i) => {
        const diff = !!l.trim() && !seen.has(norm(l));
        return <span key={i} className={diff ? mark : undefined} data-diff={diff ? mark : undefined}>{l ? highlightSql(l) : "​"}</span>;
      })}
    </pre>
  );
}

/**
 * "Manter no banco": o que mudou fora do hub vira uma requisição (o SQL que leva o esperado até o banco). Ela segue o
 * caminho normal e vira versão para os bancos do escopo; neste banco, o deploy só registra, porque a mudança já está.
 */
function KeepDrift({ targetId }: { targetId: number }) {
  const { me } = useSession();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [jira, setJira] = useState("");
  const [error, setError] = useState<string | null>(null);
  if (!me?.can_approve) return null;
  async function create() {
    setError(null);
    try { const r = await api.keepDrift(targetId, jira.trim() || undefined); navigate(`/requests/${r.id}`); }
    catch (e) { setError((e as Error).message); }
  }
  if (!open) return <button type="button" onClick={() => setOpen(true)}>Manter no banco…</button>;
  return (
    <div className="stack" style={{ gap: 6 }} aria-label="Manter no banco">
      <span className="small">
        Vira uma requisição com o SQL que leva o esperado até o banco. Ela passa pelo check e pela aprovação e vira
        versão para os bancos do escopo; neste banco, o deploy só registra, porque a mudança já está aqui.
      </span>
      <label className="small">Demanda do Jira (opcional)
        <input aria-label="Demanda do Jira" className="mono" placeholder="DB-312 ou o link" value={jira}
          onChange={(e) => setJira(e.target.value)} /></label>
      {error && <div className="alert bad">{error}</div>}
      <div className="row" style={{ gap: 8 }}>
        <button type="button" className="outline" onClick={create}>Criar requisição</button>
        <button type="button" onClick={() => setOpen(false)}>Cancelar</button>
      </div>
    </div>
  );
}

/** O drift está sendo mantido: a requisição ainda não chegou a este banco. */
function KeptPanel({ request }: { request: { id: number; title: string } }) {
  return (
    <aside className="panel stack drift-aside" aria-label="Drift mantido">
      <span className="badge ok">mantido no banco</span>
      <h3 style={{ margin: 0 }}>Vai virar versão</h3>
      <Link to={`/requests/${request.id}`}>#{request.id} {request.title}</Link>
      <span className="small muted">
        Depois de aprovada e com a versão fechada, o deploy leva a mudança aos bancos do escopo. Quando chegar a este, ele só registra (a mudança
        já está aqui) e o drift some na próxima comparação.
      </span>
    </aside>
  );
}

function RedPanel({ reasons, keep }: { reasons: string[]; keep?: ReactNode }) {
  return (
    <aside className="panel stack drift-aside" aria-label="Motivos do vermelho">
      <span className="badge bad" style={{ alignSelf: "flex-start" }}>DBA analisa</span>
      <h3 style={{ margin: 0 }}>Desfazer sozinho não é seguro</h3>
      <ul className="drift-reasons">{reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
      <span className="small muted">O hub não abre correção: um DBA decide o que fazer com este banco.</span>
      {keep}
    </aside>
  );
}

const FIX_LABEL: Record<DriftFix["status"], string> = {
  awaiting_dba: "aguardando DBA", approved: "na fila para desfazer", running: "desfazendo no banco",
  applied: "desfeito", failed: "falhou ao desfazer", rejected: "não desfeito", superseded: "substituída",
};
const FIX_TONE: Partial<Record<DriftFix["status"], string>> = {
  awaiting_dba: "warn", approved: "run", running: "run", applied: "ok", failed: "bad",
};
const FIX_TITLE: Record<DriftFix["status"], string> = {
  awaiting_dba: "Desfazer no banco?", approved: "Desfazendo no banco…", running: "Desfazendo no banco…",
  applied: "Banco de volta ao esperado", failed: "Não deu para desfazer", rejected: "Ficou como está",
  superseded: "O drift mudou",
};

/** A correção aberta sozinha no amarelo: o DBA desfaz no banco (o deployer roda o SQL) ou não desfaz. */
function DecisionPanel({ fix, onDecided, keep }: { fix: DriftFix; onDecided: () => void; keep?: ReactNode }) {
  const { me } = useSession();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const waiting = fix.status === "awaiting_dba";
  const canDecide = !!me?.can_approve && waiting;
  const actions = sqlActions(fix.script_sql);
  const lint = fix.lint ?? [];

  async function decide(decision: "approved" | "rejected") {
    setError(null);
    try { await api.decideDriftFix(fix.id, decision, decision === "rejected" ? reason.trim() : undefined); setRejecting(false); onDecided(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <aside className="panel stack drift-aside" aria-label="Correção de drift">
      <span className={`badge ${FIX_TONE[fix.status] ?? ""}`} style={{ alignSelf: "flex-start" }}>{FIX_LABEL[fix.status]}</span>
      <h3 style={{ margin: 0 }}>{FIX_TITLE[fix.status]}</h3>
      <ul className="drift-actions" aria-label="O que roda no banco">
        {actions.map((a, i) => <li key={i} className={`tone-${actionTone(a)}`}>{a}</li>)}
      </ul>
      {waiting && (
        <ul className="drift-checks small" aria-label="Conferências">
          <li>✓ testado numa cópia: volta ao esperado</li>
          <li>✓ sem perda de dados</li>
          {lint.length === 0 ? <li>✓ lint sem avisos</li> : (
            <li className="warn-text">
              <details aria-label="Avisos do lint">
                <summary>! {lint.length} aviso(s) do lint</summary>
                <ul>{lint.map((f, i) => <li key={i}><code>{f.rule}</code> {f.message}</li>)}</ul>
              </details>
            </li>
          )}
        </ul>
      )}
      {fix.reason && <span className="small">Motivo: {fix.reason}</span>}
      {canDecide && !rejecting && (
        <>
          <HoldButton tone="danger" label="Segure para desfazer no banco" onConfirm={() => decide("approved")} />
          {keep}
          <button type="button" onClick={() => setRejecting(true)}>Ignorar…</button>
        </>
      )}
      {canDecide && rejecting && (
        <div className="stack" style={{ gap: 6 }}>
          <label className="small">Por que ignorar
            <textarea aria-label="Motivo da recusa" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
          <span className="small muted">Nada muda no banco e o drift continua aparecendo.</span>
          <div className="row" style={{ gap: 8 }}>
            <button type="button" className="outline" disabled={!reason.trim()} onClick={() => decide("rejected")}>Confirmar</button>
            <button type="button" onClick={() => setRejecting(false)}>Cancelar</button>
          </div>
        </div>
      )}
      {waiting && !me?.can_approve && <span className="small muted">Quem decide é um DBA.</span>}
      {error && <div className="alert bad">{error}</div>}
      <span className="small muted">
        Correção #{fix.id} · {fmtTime(fix.created_at)}
        {fix.decided_by && <> · {fix.status === "rejected" ? "recusada" : "aprovada"} por {fix.decided_by.github_login}</>}
      </span>
      <details>
        <summary className="small">SQL que {waiting ? "vai rodar" : "rodou"}</summary>
        <SqlBlock sql={fix.script_sql} />
      </details>
      {fix.log && (
        <details>
          <summary className="small">Log da correção</summary>
          <pre style={{ whiteSpace: "pre-wrap" }}>{fix.log}</pre>
        </details>
      )}
    </aside>
  );
}
