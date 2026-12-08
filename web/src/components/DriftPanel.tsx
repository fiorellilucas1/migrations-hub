import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { SqlBlock } from "./Code";
import { fmtTime } from "./CheckRunView";
import { HoldButton } from "./HoldButton";
import { useSession } from "../session";
import type { DriftCheck, DriftCheckSummary, DriftColor, DriftFix, DriftItem } from "../types";

const POLL_MS = 3000;

export const DRIFT_LABEL: Record<DriftColor, string> = { ok: "sem drift", yellow: "drift: volta testada", red: "drift: DBA analisa" };
export const DRIFT_TONE: Record<DriftColor, string> = { ok: "ok", yellow: "warn", red: "bad" };

export function DriftBadge({ color, status }: { color: DriftColor | null | undefined; status?: string | null }) {
  if (status === "queued" || status === "running") return <span className="badge run">comparando…</span>;
  if (status === "skipped") return <span className="badge">sem v0</span>;
  if (!color) return <span className="muted small">{status === "error" ? "erro na comparação" : "não comparado"}</span>;
  return <span className={`badge ${DRIFT_TONE[color]}`}>{DRIFT_LABEL[color]}</span>;
}

const KIND: Record<DriftItem["kind"], string> = {
  extra: "só no banco", missing: "falta no banco", changed: "diferente", renamed: "renomeada",
};

/**
 * Aba Drift do banco: a última comparação do schema com o esperado (v0 + versões aplicadas), o que mudou objeto a
 * objeto, o SQL que volta ao esperado (já testado numa cópia) e, no vermelho, por que um DBA precisa olhar.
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

  const shown = latest;
  return (
    <section className="panel stack" aria-label="Drift">
      <div className="row">
        <h2 style={{ margin: 0 }}>Drift</h2>
        {shown && <DriftBadge color={shown.color} status={shown.status} />}
        {canRequest && (
          <button type="button" className="outline" onClick={request} disabled={busy} style={{ marginLeft: "auto" }}>
            Verificar agora
          </button>
        )}
      </div>
      <span className="muted small">
        O hub compara o schema do banco com o esperado (a v0 do escopo + as versões aplicadas nele) uma vez por dia e
        quando alguém pede. Com diferença, gera o SQL que volta ao esperado e testa numa cópia descartável.
      </span>
      {error && <div className="alert bad">{error}</div>}
      {!loaded && !error && <p className="muted">Carregando…</p>}
      {loaded && !shown && <p className="muted">Este banco ainda não foi comparado.</p>}
      {fix && <FixCard fix={fix} onDecided={load} />}
      {shown && <DriftResult d={shown} />}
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

function DriftResult({ d }: { d: DriftCheck }) {
  const items = d.items ?? [];
  const reasons = d.reasons ?? [];
  const versions = d.expected_versions ?? [];
  return (
    <div className="stack">
      <span className="small muted">
        #{d.id} · {d.requested_by ? `pedida por ${d.requested_by.github_login}` : "comparação diária"} ·{" "}
        {fmtTime(d.finished_at ?? d.started_at ?? d.created_at)}
        {d.status === "done" && <> · esperado: v0 + {versions.length ? versions.map((v) => `v${v}`).join(", ") : "nenhuma versão"}</>}
      </span>
      {d.status === "queued" && <p className="muted">Na fila: o deployer compara quando não há deploy neste banco.</p>}
      {d.status === "running" && <p className="muted">Comparando…</p>}
      {d.status === "error" && <div className="alert bad">A comparação não terminou (erro do hub). Veja o log.</div>}
      {d.status === "skipped" && <div className="alert warn">Não comparado: {reasons.join(" ")}</div>}
      {d.color === "ok" && <div className="alert ok">O schema do banco é o esperado.</div>}
      {d.color === "yellow" && (
        <div className="alert warn">
          {items.length} diferença(s). O SQL de volta foi testado numa cópia do banco: o schema fica igual ao esperado
          e nenhum dado se perde.
        </div>
      )}
      {d.color === "red" && (
        <div className="alert bad" aria-label="Motivos do vermelho">
          <strong>{items.length} diferença(s) sem volta automática. Um DBA precisa analisar:</strong>
          <ul style={{ margin: "6px 0 0" }}>{reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
        </div>
      )}
      {items.length > 0 && (
        <div className="stack" aria-label="Diferenças">
          {items.map((it, i) => <DriftItemView key={`${it.object_key}-${i}`} it={it} />)}
        </div>
      )}
      {d.script_sql && (
        <details>
          <summary><strong>SQL de volta ao esperado</strong></summary>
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

function DriftItemView({ it }: { it: DriftItem }) {
  return (
    <details className="stack">
      <summary className="row">
        <code>{it.object_type.toLowerCase()}</code>
        <strong className="mono">{it.object_key}</strong>
        <span className="badge">{KIND[it.kind] ?? it.kind}</span>
        {it.renamed.length > 0 && <span className="small muted">{it.renamed.join(", ")}</span>}
        {it.cascade.length > 0 && <span className="small muted">junto: {it.cascade.join(", ")}</span>}
      </summary>
      <div className="drift-cols" style={{ marginTop: 6 }}>
        <div><p className="eyebrow">No banco</p><pre>{it.photo_ddl ?? "(não existe)"}</pre></div>
        <div><p className="eyebrow">Esperado</p><pre>{it.expected_ddl ?? "(não existe)"}</pre></div>
      </div>
      {it.revert_sql ? <SqlBlock sql={it.revert_sql} /> : <div className="alert warn small">Sem SQL de volta para este objeto.</div>}
    </details>
  );
}

const FIX_LABEL: Record<DriftFix["status"], string> = {
  awaiting_dba: "aguardando DBA", approved: "aprovada · na fila do deployer", running: "rodando no banco",
  applied: "aplicada", failed: "falhou", rejected: "recusada", superseded: "substituída",
};
const FIX_TONE: Partial<Record<DriftFix["status"], string>> = {
  awaiting_dba: "warn", approved: "run", running: "run", applied: "ok", failed: "bad",
};

/** A correção do banco: aberta sozinha no amarelo, um DBA aprova e o deployer roda o SQL de volta. */
function FixCard({ fix, onDecided }: { fix: DriftFix; onDecided: () => void }) {
  const { me } = useSession();
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const canDecide = !!me?.can_approve && fix.status === "awaiting_dba";

  async function decide(decision: "approved" | "rejected") {
    setError(null);
    try { await api.decideDriftFix(fix.id, decision, decision === "rejected" ? reason.trim() : undefined); setRejecting(false); onDecided(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <div className={`panel stack ${fix.status === "awaiting_dba" ? "drift-fix" : ""}`} aria-label="Correção de drift">
      <div className="row">
        <strong>Correção #{fix.id}</strong>
        <span className={`badge ${FIX_TONE[fix.status] ?? ""}`}>{FIX_LABEL[fix.status]}</span>
        <span className="muted small">
          aberta pela comparação #{fix.drift_check_id} · {fmtTime(fix.created_at)}
          {fix.decided_by && <> · {fix.status === "rejected" ? "recusada" : "aprovada"} por {fix.decided_by.github_login}</>}
        </span>
      </div>
      {fix.status === "awaiting_dba" && (
        <span className="small">
          A volta foi testada numa cópia e não perde dados. Aprovada, o deployer compara o banco de novo e, se o SQL
          ainda for o mesmo, roda no banco numa transação e compara depois. Vale só para este banco: não vira versão.
        </span>
      )}
      {fix.reason && <span className="small">Motivo: {fix.reason}</span>}
      {!!fix.lint?.length && (
        <div className="alert warn small" aria-label="Avisos do lint">
          <strong>Lint ({fix.lint.length}): a cópia não tem dados, veja o custo no banco real antes de aprovar.</strong>
          <ul style={{ margin: "6px 0 0" }}>
            {fix.lint.map((f, i) => <li key={i}><code>{f.rule}</code> {f.message}{f.statement && <> · <code>{f.statement}</code></>}</li>)}
          </ul>
        </div>
      )}
      <details open={fix.status === "awaiting_dba"}>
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
      {canDecide && !rejecting && (
        <div className="row" style={{ gap: 8 }}>
          <HoldButton label="Segure para aprovar e rodar no banco" onConfirm={() => decide("approved")} />
          <button type="button" onClick={() => setRejecting(true)}>Recusar…</button>
        </div>
      )}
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
  );
}
