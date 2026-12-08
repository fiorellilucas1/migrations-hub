import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { SqlBlock } from "./Code";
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

/** O que desfazer faz com cada objeto, pelo tipo da diferença. */
const VERB: Record<DriftItem["kind"], { verb: string; tone: string; what: string }> = {
  extra: { verb: "apagar", tone: "bad", what: "existe só no banco" },
  missing: { verb: "recriar", tone: "ok", what: "falta no banco" },
  changed: { verb: "alterar", tone: "warn", what: "diferente do esperado" },
  renamed: { verb: "renomear de volta", tone: "warn", what: "renomeada no banco" },
};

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

type StepState = "done" | "current" | "run" | "bad" | "todo";

/** Andamento: do drift detectado ao banco de volta no esperado. */
function Steps({ steps }: { steps: { label: string; state: StepState }[] }) {
  return (
    <ol className="drift-steps" aria-label="Andamento">
      {steps.map((s) => (
        <li key={s.label} aria-current={s.state === "current" || s.state === "run" ? "step" : undefined}>
          <span className={`drift-step ${s.state}`}>{s.label}</span>
        </li>
      ))}
    </ol>
  );
}

function fixSteps(status: DriftFix["status"]) {
  const s = (label: string, state: StepState) => ({ label, state });
  const head = [s("Drift detectado", "done"), s("Desfazer testado na cópia", "done")];
  switch (status) {
    case "awaiting_dba": return [...head, s("Aguardando DBA", "current"), s("Desfazendo no banco", "todo"), s("Banco no esperado", "todo")];
    case "approved": return [...head, s("Aprovado pelo DBA", "done"), s("Na fila para desfazer", "run"), s("Banco no esperado", "todo")];
    case "running": return [...head, s("Aprovado pelo DBA", "done"), s("Desfazendo no banco", "run"), s("Banco no esperado", "todo")];
    case "applied": return [...head, s("Aprovado pelo DBA", "done"), s("Desfeito no banco", "done"), s("Banco no esperado", "done")];
    case "failed": return [...head, s("Aprovado pelo DBA", "done"), s("Falhou ao desfazer", "bad"), s("Banco no esperado", "todo")];
    case "rejected": return [...head, s("Recusado: o banco não mudou", "bad")];
    case "superseded": return [...head, s("Substituído: o drift mudou", "todo")];
  }
}

/**
 * Aba Drift do banco: a última comparação do schema com o esperado (v0 + versões aplicadas), o que mudou objeto a
 * objeto e o que desfazer faz com cada um. No amarelo, a correção aberta sozinha: o DBA desfaz no banco ou recusa.
 */
export function DriftPanel({ targetId, canRequest, onLatest }:
  { targetId: number; canRequest: boolean; onLatest?: (d: DriftCheck | null) => void }) {
  const [latest, setLatest] = useState<DriftCheck | null>(null);
  const [history, setHistory] = useState<DriftCheckSummary[]>([]);
  const [fix, setFix] = useState<DriftFix | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => api.getDrift(targetId)
    .then((r) => { setLatest(r.latest); setHistory(r.history); setFix(r.fix); setLoaded(true); })
    .catch((e) => setError(e.message)), [targetId]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (loaded) onLatest?.(latest); }, [latest, loaded, onLatest]);
  const busy = latest?.status === "queued" || latest?.status === "running";
  const fixBusy = fix?.status === "approved" || fix?.status === "running";
  useEffect(() => {
    if (!busy && !fixBusy) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [busy, fixBusy, latest, fix, load]);

  async function request() {
    setError(null);
    try { setLatest(await api.requestDrift(targetId)); load(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <section className="panel stack" aria-label="Drift">
      <div className="row">
        <h2 style={{ margin: 0 }}>Drift</h2>
        {latest && <DriftBadge color={latest.color} status={latest.status} />}
        {canRequest && (
          <button type="button" className="outline" onClick={request} disabled={busy} style={{ marginLeft: "auto" }}>
            Verificar agora
          </button>
        )}
      </div>
      <span className="muted small">
        Drift é o schema do banco diferente do esperado (a v0 do escopo + as versões aplicadas nele), por mudança feita
        fora do hub. O hub compara uma vez por dia e quando alguém pede.
      </span>
      {error && <div className="alert bad">{error}</div>}
      {!loaded && !error && <p className="muted">Carregando…</p>}
      {loaded && !latest && <p className="muted">Este banco ainda não foi comparado.</p>}
      {fix && <FixCard fix={fix} versions={latest?.expected_versions ?? []} onDecided={load} />}
      {latest && <DriftResult d={latest} />}
      {history.length > 1 && (
        <details>
          <summary><strong>Histórico</strong> <span className="muted">({history.length})</span></summary>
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
    </section>
  );
}

const expectedLabel = (versions: number[]) =>
  `v0 + ${versions.length ? versions.map((v) => `v${v}`).join(", ") : "nenhuma versão"}`;

function DriftResult({ d }: { d: DriftCheck }) {
  const items = d.items ?? [];
  const reasons = d.reasons ?? [];
  return (
    <div className="stack">
      <span className="small muted">
        Comparação #{d.id} · {d.requested_by ? `pedida por ${d.requested_by.github_login}` : "comparação diária"} ·{" "}
        {fmtTime(d.finished_at ?? d.started_at ?? d.created_at)}
        {d.status === "done" && <> · esperado: {expectedLabel(d.expected_versions ?? [])}</>}
      </span>
      {d.status === "queued" && <p className="muted">Na fila: o deployer compara quando não há deploy neste banco.</p>}
      {d.status === "running" && <p className="muted">Comparando…</p>}
      {d.status === "error" && <div className="alert bad">A comparação não terminou (erro do hub). Veja o log.</div>}
      {d.status === "skipped" && <div className="alert warn">Não comparado: {reasons.join(" ")}</div>}
      {d.color === "ok" && <div className="alert ok">O schema do banco é o esperado.</div>}
      {d.color === "red" && (
        <>
          <Steps steps={[{ label: "Drift detectado", state: "done" }, { label: "Desfazer não passou no teste", state: "bad" },
            { label: "DBA analisa", state: "current" }]} />
          <div className="alert bad" aria-label="Motivos do vermelho">
            <strong>Desfazer sozinho não é seguro. Um DBA precisa analisar:</strong>
            <ul style={{ margin: "6px 0 0" }}>{reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
          </div>
        </>
      )}
      {items.length > 0 && (
        <div className="drift-items" aria-label="Diferenças">
          <div className="drift-items-head small muted">
            <span>{items.length} diferença(s) · o que desfazer faz com cada uma</span>
          </div>
          {items.map((it, i) => <DriftItemView key={`${it.object_key}-${i}`} it={it} open={items.length <= 3} />)}
        </div>
      )}
      {d.script_sql && (
        <details>
          <summary><strong>SQL que desfaz o drift</strong> <span className="muted small">(volta ao esperado)</span></summary>
          <SqlBlock sql={d.script_sql} />
        </details>
      )}
      {d.log && (
        <details>
          <summary>Log</summary>
          <pre style={{ whiteSpace: "pre-wrap" }}>{d.log}</pre>
        </details>
      )}
    </div>
  );
}

const CONTEXT = 2;

/**
 * DDL com as linhas que não existem do outro lado marcadas (sai em vermelho, entra em verde). Com `fold`, as linhas
 * iguais longe de uma marcada viram "… N linhas iguais".
 */
function DdlLines({ ddl, other, mark, fold }: { ddl: string | null; other: string | null; mark: "del" | "add"; fold: boolean }) {
  if (!ddl) return <pre className="drift-ddl muted">(não existe)</pre>;
  const norm = (l: string) => l.trim().replace(/,$/, "");
  const seen = new Set((other ?? "").split("\n").map(norm));
  const lines = ddl.split("\n").map((l) => ({ l, diff: !!l.trim() && !seen.has(norm(l)) }));
  const keep = lines.map((_, i) => !fold || i === 0 || i === lines.length - 1
    || lines.slice(Math.max(0, i - CONTEXT), i + CONTEXT + 1).some((y) => y.diff));
  const out: JSX.Element[] = [];
  for (let i = 0; i < lines.length; i++) {
    if (keep[i]) {
      const { l, diff } = lines[i];
      out.push(<span key={i} className={diff ? mark : undefined} data-diff={diff ? mark : undefined}>{l || "​"}</span>);
      continue;
    }
    let j = i;
    while (j < lines.length && !keep[j]) j++;
    out.push(<span key={i} className="fold">… {j - i} linha(s) iguais</span>);
    i = j - 1;
  }
  return <pre className="drift-ddl">{out}</pre>;
}

function DriftItemView({ it, open }: { it: DriftItem; open: boolean }) {
  const v = VERB[it.kind] ?? { verb: it.kind, tone: "", what: it.kind };
  const [full, setFull] = useState(false);
  const actions = sqlActions(it.revert_sql);
  const long = Math.max((it.photo_ddl ?? "").split("\n").length, (it.expected_ddl ?? "").split("\n").length) > 12;
  return (
    <details className="drift-item" open={open}>
      <summary className="row">
        <span className="small muted">{noun(it.object_type, 1)}</span>
        <strong className="mono">{it.object_key}</strong>
        <span className="small muted">{v.what}</span>
        {it.renamed.length > 0 && <span className="small muted">· {it.renamed.join(", ")}</span>}
        {it.cascade.length > 0 && <span className="small muted">· junto: {it.cascade.join(", ")}</span>}
      </summary>
      <div className="row" style={{ gap: 6, marginTop: 6 }} aria-label="O que desfazer faz">
        <span className="small muted">Desfazer vai:</span>
        {actions.length
          ? actions.map((a, i) => <span key={i} className={`badge ${actionTone(a)}`}>{a}</span>)
          : <span className={`badge ${v.tone}`}>{v.verb}</span>}
      </div>
      <div className="drift-cols" style={{ marginTop: 8 }}>
        <div><p className="eyebrow">No banco agora</p><DdlLines ddl={it.photo_ddl} other={it.expected_ddl} mark="del" fold={long && !full} /></div>
        <div><p className="eyebrow">Esperado (depois de desfazer)</p><DdlLines ddl={it.expected_ddl} other={it.photo_ddl} mark="add" fold={long && !full} /></div>
      </div>
      <div className="row" style={{ gap: 10, marginTop: 6 }}>
        {long && <button type="button" className="drift-link small" onClick={() => setFull(!full)}>{full ? "Só o que muda" : "Ver o DDL inteiro"}</button>}
      </div>
      {it.revert_sql
        ? <details style={{ marginTop: 6 }}><summary className="small">SQL deste objeto</summary><SqlBlock sql={it.revert_sql} /></details>
        : <div className="alert warn small">Sem SQL para desfazer este objeto.</div>}
    </details>
  );
}

const FIX_LABEL: Record<DriftFix["status"], string> = {
  awaiting_dba: "aguardando DBA", approved: "aprovada · na fila para desfazer", running: "desfazendo no banco",
  applied: "desfeita · banco no esperado", failed: "falhou ao desfazer", rejected: "recusada · banco não mudou",
  superseded: "substituída",
};
const FIX_TONE: Partial<Record<DriftFix["status"], string>> = {
  awaiting_dba: "warn", approved: "run", running: "run", applied: "ok", failed: "bad",
};

/** A correção do drift: aberta sozinha no amarelo; o DBA desfaz no banco (o deployer roda) ou recusa. */
function FixCard({ fix, versions, onDecided }: { fix: DriftFix; versions: number[]; onDecided: () => void }) {
  const { me } = useSession();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const waiting = fix.status === "awaiting_dba";
  const canDecide = !!me?.can_approve && waiting;
  const actions = sqlActions(fix.script_sql);

  async function decide(decision: "approved" | "rejected") {
    setError(null);
    try { await api.decideDriftFix(fix.id, decision, decision === "rejected" ? reason.trim() : undefined); setRejecting(false); onDecided(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <div className={`panel stack ${waiting ? "drift-fix" : ""}`} aria-label="Correção de drift">
      <div className="row">
        <strong>Correção #{fix.id}: desfazer o drift no banco</strong>
        <span className={`badge ${FIX_TONE[fix.status] ?? ""}`}>{FIX_LABEL[fix.status]}</span>
        <span className="muted small">
          aberta pela comparação #{fix.drift_check_id} · {fmtTime(fix.created_at)}
          {fix.decided_by && <> · {fix.status === "rejected" ? "recusada" : "aprovada"} por {fix.decided_by.github_login}</>}
        </span>
      </div>
      <Steps steps={fixSteps(fix.status)} />
      {fix.reason && <span className="small">Motivo: {fix.reason}</span>}
      {!!fix.lint?.length && (
        <div className="alert warn small" aria-label="Avisos do lint">
          <strong>Lint ({fix.lint.length}): a cópia não tem dados, veja o custo no banco real antes de desfazer.</strong>
          <ul style={{ margin: "6px 0 0" }}>
            {fix.lint.map((f, i) => <li key={i}><code>{f.rule}</code> {f.message}{f.statement && <> · <code>{f.statement}</code></>}</li>)}
          </ul>
        </div>
      )}
      {waiting && (
        <div className="drift-choices">
          <div className="drift-choice undo" aria-label="Desfazer no banco">
            <h3>Desfazer no banco</h3>
            <span className="small">
              O banco volta ao esperado ({expectedLabel(versions)}) e as mudanças feitas fora do hub somem. Testado
              numa cópia, sem perda de dados. Vai rodar:
            </span>
            <ul className="drift-actions" aria-label="O que vai rodar no banco">
              {actions.map((a, i) => <li key={i}><span className={`badge ${actionTone(a)}`}>{a}</span></li>)}
            </ul>
            <span className="small muted">
              Antes de rodar, o deployer compara de novo; se o SQL mudou, não roda. Vale só para este banco: não vira versão.
            </span>
            {canDecide && !rejecting && (
              <HoldButton tone="danger" label="Segure para desfazer no banco" onConfirm={() => decide("approved")} />
            )}
          </div>
          <div className="drift-choice" aria-label="Não desfazer">
            <h3>Não desfazer</h3>
            <span className="small">
              Nada muda no banco e o drift continua aparecendo nas comparações. Para manter a mudança de vez, abra uma
              requisição com ela.
            </span>
            {canDecide && !rejecting && <button type="button" onClick={() => setRejecting(true)}>Recusar…</button>}
            {canDecide && rejecting && (
              <div className="stack" style={{ gap: 6 }}>
                <label className="small">Motivo da recusa
                  <textarea aria-label="Motivo da recusa" rows={2} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
                <div className="row" style={{ gap: 8 }}>
                  <button type="button" className="outline" disabled={!reason.trim()} onClick={() => decide("rejected")}>Recusar</button>
                  <button type="button" onClick={() => setRejecting(false)}>Cancelar</button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
      {waiting && !me?.can_approve && <span className="small muted">Quem decide é um DBA (quem pode aprovar).</span>}
      <details>
        <summary>SQL da correção</summary>
        <SqlBlock sql={fix.script_sql} />
      </details>
      {fix.log && (
        <details>
          <summary>Log da correção</summary>
          <pre style={{ whiteSpace: "pre-wrap" }}>{fix.log}</pre>
        </details>
      )}
      {error && <div className="alert bad">{error}</div>}
    </div>
  );
}
