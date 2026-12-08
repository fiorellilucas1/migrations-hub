import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { SqlBlock } from "../components/Code";
import { fmtTime } from "../components/CheckRunView";
import { DriftBadge, DriftPanel } from "../components/DriftPanel";
import { HoldButton } from "../components/HoldButton";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import type { AppliedMigration, Deployment, DriftCheck, PendingVersion, TargetDatabase } from "../types";

const POLL_MS = 2000;
const busy = (h: Deployment[]) => h.some((d) => d.status === "queued" || d.status === "running");
type Msg = { kind: "ok" | "bad"; text: string } | null;
const list = (vs: number[]) => vs.map((v) => `v${v}`).join(vs.length === 2 ? " e " : ", ");

/**
 * Um banco de destino como linha do tempo: as pendentes em cima (clicar escolhe até onde aplicar), a linha da
 * versão atual, e as aplicadas embaixo, cada uma com "Reverter…" (cria a requisição que desfaz a versão para a
 * frente). À direita, o cartão do deploy (de onde para onde, o SQL e o botão) e, fechado, o rollback de emergência.
 */
export function TargetDetail() {
  const id = Number(useParams().id);
  const navigate = useNavigate();
  const { me } = useSession();
  const [target, setTarget] = useState<TargetDatabase | null>(null);
  const [applied, setApplied] = useState<AppliedMigration[]>([]);
  const [pending, setPending] = useState<PendingVersion[]>([]);
  const [history, setHistory] = useState<Deployment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [deployTo, setDeployTo] = useState<number | null>(null);
  const [confirmRevert, setConfirmRevert] = useState<number | null>(null);
  const [message, setMessage] = useState<Msg>(null);
  const [override, setOverride] = useState("");
  const [drift, setDrift] = useState<DriftCheck | null>(null);
  const [tab, setTab] = useState<"versions" | "drift">(window.location.hash === "#drift" ? "drift" : "versions");
  function pick(t: "versions" | "drift") {
    setTab(t);
    window.history.replaceState(null, "", t === "drift" ? "#drift" : window.location.pathname);
  }

  const load = useCallback(() =>
    Promise.all([api.listTargets(), api.appliedMigrations(id), api.pendingVersions(id), api.listDeployments(id)])
      .then(([t, a, p, h]) => {
        const found = t.items.find((x) => x.id === id);
        if (!found) throw new Error(`Banco de destino ${id} não encontrado.`);
        setTarget(found); setApplied(a.items); setPending(p.items); setHistory(h.items);
      })
      .catch((e) => setError(e.message)), [id]);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!busy(history)) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [history, load]);

  if (error) return <div className="alert bad">{error}</div>;
  if (!target) return <p className="muted">Carregando…</p>;
  const isDba = me?.role === "dba";
  const canDeploy = !!me?.[`can_deploy_${target.environment}`];
  const running = busy(history);

  // Alvo do deploy: a pendente escolhida (padrão: a última). Roda tudo da primeira pendente até ele, em ordem.
  const top = deployTo ?? pending.at(-1)?.version_number ?? null;
  const toRun = pending.filter((p) => top !== null && p.version_number <= top);
  const blocked = toRun.filter((p) => p.blocked_reason);
  const current = target.current_version;
  const latestApplied = applied[0];

  async function run(action: () => Promise<{ items: Deployment[] }>, what: string) {
    setMessage(null);
    try {
      const r = await action();
      setMessage({ kind: "ok", text: `${r.items.length} ${what} na fila: ${list(r.items.map((d) => d.version_number))}.` });
      setDeployTo(null); setOverride(""); load();
    } catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); }
  }

  async function revert(v: number) {
    setMessage(null);
    try { const r = await api.revertVersion(v); navigate(`/requests/${r.id}`); }
    catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); setConfirmRevert(null); }
  }

  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to="/databases">bancos</Link> / {target.client} / {target.environment}</span>
        <div className="row">
          <h1>{target.client}/{target.environment}</h1>
          <span className={`badge ${target.environment === "prod" ? "env-prod" : ""}`}>{target.environment}</span>
        </div>
      </div>

      <div className="page-tabs" role="tablist" aria-label="Banco">
        <button type="button" role="tab" aria-selected={tab === "versions"} onClick={() => pick("versions")}>Versões</button>
        <button type="button" role="tab" aria-selected={tab === "drift"} onClick={() => pick("drift")}>
          Drift <DriftBadge color={drift ? drift.color ?? target.drift_color : target.drift_color}
            status={drift ? drift.status : target.drift_status} />
        </button>
      </div>

      {tab === "drift" ? <DriftPanel targetId={id} canRequest={canDeploy || !!me?.can_approve} onLatest={setDrift} /> : (
      <div className="timeline-layout">
        <section className="panel" aria-label="Versões">
          <div className="row"><h2 style={{ margin: 0 }}>Versões</h2>
            {pending.length > 0 && <span className="muted small">clique numa pendente para escolher até onde aplicar</span>}</div>
          {running && <p className="muted small">Há deploy na fila ou rodando neste banco; a tela atualiza sozinha.</p>}
          {message && <div className={`alert ${message.kind}`}>{message.text}</div>}

          <ol className="timeline">
            {[...pending].reverse().map((p) => {
              const inRun = top !== null && p.version_number <= top;
              const isTarget = p.version_number === top;
              return (
                <li key={p.version_number}>
                  <button type="button" className={`tl-row pending ${inRun ? "in-run" : ""}`} aria-pressed={isTarget}
                    aria-label={`Aplicar até a v${p.version_number}`} onClick={() => setDeployTo(p.version_number)}>
                    <span className={`tl-dot ${isTarget ? "target" : inRun ? "run" : ""}`} aria-hidden="true" />
                    <strong className="mono">v{p.version_number}</strong>
                    <span>#{p.request_id} {p.title}</span><code className="muted small">{p.scope}</code>
                    <span className="tl-state">{isTarget ? "alvo · vai rodar" : inRun ? "vai rodar" : "fica pendente"}</span>
                    {p.blocked_reason && <span className="tl-blocked small" title={p.blocked_reason}>⏸ {p.blocked_reason}</span>}
                  </button>
                </li>
              );
            })}
            <li className="tl-current" aria-label="Versão atual do banco">
              <span>VERSÃO ATUAL DO BANCO: {current != null ? `v${current}` : "nenhuma"}</span>
            </li>
            {applied.map((a) => (
              <li key={a.migration_id} className="tl-row applied">
                <span className="tl-dot done" aria-hidden="true">✓</span>
                <strong className="mono">v{a.version_number}</strong>
                <Link to={`/requests/${a.request_id}`}>#{a.request_id} {a.title}</Link><code className="muted small">{a.scope}</code>
                <span className="tl-state muted small">aplicada {fmtTime(a.applied_at)}</span>
                <span className="tl-action">
                  {a.reverted_by != null ? <span className="badge">revertida pela v{a.reverted_by}</span>
                    : a.revert_request_id != null ? <Link to={`/requests/${a.revert_request_id}`}>reversão #{a.revert_request_id}</Link>
                    : isDba && (confirmRevert === a.version_number ? (
                      <span className="row" style={{ gap: 6 }}>
                        <span className="small">Criar a reversão da v{a.version_number}?</span>
                        <button type="button" className="outline" onClick={() => revert(a.version_number)}>Criar</button>
                        <button type="button" onClick={() => setConfirmRevert(null)}>Cancelar</button>
                      </span>
                    ) : <button type="button" onClick={() => setConfirmRevert(a.version_number)} aria-label={`Reverter v${a.version_number}`}>Reverter…</button>)}
                </span>
              </li>
            ))}
            {!applied.length && <li className="muted small" style={{ padding: "8px 4px" }}>Nada aplicado pelo hub neste banco.</li>}
          </ol>

          <details>
            <summary><strong>Histórico de deploys</strong> <span className="muted">({history.length})</span></summary>
            <div className="stack" style={{ paddingTop: 8 }}>
              {!history.length && <p className="muted">Nenhum deploy ainda.</p>}
              {history.map((d) => <DeploymentView key={d.id} d={d} />)}
            </div>
          </details>
        </section>

        <aside className="actions">
          {canDeploy && top !== null && (
            <section className="panel deploy-card" aria-label="Deploy">
              <p className="eyebrow">Deploy em {target.client}/{target.environment}</p>
              <div className="from-to mono"><span>{current != null ? `v${current}` : "—"}</span><span aria-hidden="true">→</span><strong>v{top}</strong></div>
              <span>Roda <strong>{toRun.length} versão(ões)</strong>, uma por vez: <strong>{list(toRun.map((p) => p.version_number))}</strong>.</span>
              <details>
                <summary>Ver o SQL ({toRun.length})</summary>
                <div className="stack" style={{ paddingTop: 8 }}>
                  {toRun.map((p) => (
                    <div key={p.version_number} className="stack" style={{ gap: 4 }}>
                      <strong className="mono small">v{p.version_number}</strong>
                      {p.generated_sql ? <SqlBlock sql={p.generated_sql} /> : <pre>(nenhum check gerou SQL para esta versão)</pre>}
                    </div>
                  ))}
                </div>
              </details>
              {blocked.length > 0 ? (
                <div className="stack" style={{ gap: 8 }} aria-label="Fora da ordem">
                  <div className="alert warn small">
                    Fora da ordem de promoção: {blocked.map((p) => <div key={p.version_number}>v{p.version_number}: {p.blocked_reason}</div>)}
                    Aplique antes onde falta.
                  </div>
                  {isDba ? (
                    <>
                      <label className="small">Motivo para furar a ordem (fica no deploy)
                        <textarea aria-label="Motivo para furar a ordem" value={override} onChange={(e) => setOverride(e.target.value)} rows={2} /></label>
                      <HoldButton label={`Segure para furar a ordem e aplicar ${list(toRun.map((p) => p.version_number))}`} tone="danger"
                        disabled={running || !override.trim()}
                        onConfirm={() => run(() => api.deploy(id, top, override.trim()), "versão(ões)")} />
                    </>
                  ) : <span className="muted small">Só um DBA pode furar a ordem.</span>}
                </div>
              ) : (
                <HoldButton label={`Segure para aplicar ${list(toRun.map((p) => p.version_number))}`} disabled={running}
                  onConfirm={() => run(() => api.deploy(id, top), "versão(ões)")} />
              )}
            </section>
          )}
          {top === null && <section className="panel"><p className="eyebrow">Deploy</p><span className="muted">Nada pendente neste banco.</span></section>}

          <section className="panel">
            <p className="eyebrow">Reverter uma versão</p>
            <span className="muted small">
              "Reverter…" numa versão aplicada cria uma requisição nova com o SQL que a desfaz. Ela passa pelo check e pela
              aprovação e vira a próxima versão, aplicada em todos os bancos na ordem.
            </span>
          </section>

          {canDeploy && latestApplied && (
            <details className="panel emergency">
              <summary>Emergência: desfazer agora neste banco</summary>
              <div className="stack" style={{ paddingTop: 8 }}>
                <span className="small">
                  Roda o rollback da v{latestApplied.version_number} direto neste banco, sem requisição. Ela volta a ficar
                  pendente e o próximo deploy a aplica de novo, a menos que uma reversão entre antes.
                </span>
                <HoldButton label={`Desfazer a v${latestApplied.version_number} agora`} tone="danger" disabled={running}
                  onConfirm={() => run(() => api.rollback(id, applied[1]?.version_number ?? 0), "rollback(s)")} />
              </div>
            </details>
          )}
        </aside>
      </div>
      )}
    </>
  );
}

function DeploymentView({ d }: { d: Deployment }) {
  return (
    <details className="stack">
      <summary className="row">
        <strong>#{d.id}</strong>
        <span className="badge">{d.kind === "rollback" ? "rollback" : "aplicar"}</span>
        <span>versão {d.version_number}</span>
        <StatusBadge status={d.status} />
        <span className="muted small">por {d.executed_by.github_login} · {fmtTime(d.finished_at ?? d.started_at ?? d.created_at)}</span>
        {d.override_reason && <span className="badge warn" title={d.override_reason}>fora da ordem</span>}
      </summary>
      {d.override_reason && <div className="alert warn small" style={{ marginTop: 6 }}>Fora da ordem de promoção. Motivo: {d.override_reason}</div>}
      <pre style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{d.log ?? "Sem log ainda."}</pre>
    </details>
  );
}
