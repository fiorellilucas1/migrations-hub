import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api } from "../api";
import { DropDeploy } from "../components/DropDeploy";
import { SqlBlock } from "../components/Code";
import { fmtTime } from "../components/CheckRunView";
import { DriftBadge, DriftPanel } from "../components/DriftPanel";
import { HoldButton } from "../components/HoldButton";
import { ShowMore, useShowMore } from "../components/Pager";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import { usePageTitle } from "../title";
import { groupByRelease, groupName, listNames, releaseName } from "../release";
import type { AppliedMigration, Deployment, DriftCheck, PendingVersion, TargetDatabase } from "../types";

const POLL_MS = 2000;
/** Quantas versões pendentes e aplicadas aparecem antes do "Mostrar mais". */
const STEP = 10;
/** Quantas requisições de uma versão aparecem de cada vez. */
const REQS_STEP = 5;
/** Até quantas versões o deploy cita pelo nome. */
const NAMES_SHOWN = 4;
const busy = (h: Deployment[]) => h.some((d) => d.status === "queued" || d.status === "running");
type Msg = { kind: "ok" | "bad"; text: string } | null;
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/**
 * Um banco de destino como linha do tempo de versões (as da demanda: 1.2, 1.2.1): as pendentes em cima (clicar
 * escolhe até onde aplicar), a linha da versão atual, e as aplicadas embaixo, cada uma com "Reverter…" (cria a
 * requisição que desfaz a versão inteira). Cada versão abre as requisições dela. O deploy e o rollback andam pela
 * versão inteira; por dentro, o deployer roda uma requisição por vez, na ordem.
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
  const [confirmRevert, setConfirmRevert] = useState<string | null>(null);
  const [message, setMessage] = useState<Msg>(null);
  const [override, setOverride] = useState("");
  const [drift, setDrift] = useState<DriftCheck | null>(null);
  const [tab, setTab] = useState<"versions" | "drift">(window.location.hash === "#drift" ? "drift" : "versions");
  const location = useLocation();
  useEffect(() => { setTab(window.location.hash === "#drift" ? "drift" : "versions"); }, [location]);
  function pick(t: "versions" | "drift") {
    setTab(t);
    window.history.replaceState(null, "", t === "drift" ? "#drift" : window.location.pathname);
  }

  const [tries, setTries] = useState(0);  // muda a cada resposta: uma falha passageira não para a atualização sozinha
  const load = useCallback(() =>
    Promise.all([api.listTargets(), api.appliedMigrations(id), api.pendingVersions(id), api.listDeployments(id)])
      .then(([t, a, p, h]) => {
        const found = t.items.find((x) => x.id === id);
        if (!found) throw new Error(`Banco de destino ${id} não encontrado.`);
        setError(null); setTarget(found); setApplied(a.items); setPending(p.items); setHistory(h.items);
      })
      .catch((e) => setError(e.message)).finally(() => setTries((n) => n + 1)), [id]);
  usePageTitle(target ? `${target.client}/${target.environment}` : null);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!busy(history)) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [history, load, tries]);

  const pendingGroups = useMemo(() => groupByRelease(pending), [pending]);   // da mais antiga para a mais nova
  const appliedGroups = useMemo(() => groupByRelease(applied), [applied]);   // da mais nova para a mais antiga
  const pendingList = useShowMore(useMemo(() => [...pendingGroups].reverse(), [pendingGroups]), STEP);
  const appliedList = useShowMore(appliedGroups, STEP);

  if (error && !target) return <div className="alert bad">{error}</div>;
  if (!target) return <p className="muted">Carregando…</p>;
  const isDba = me?.role === "dba";
  const canDeploy = !!me?.[`can_deploy_${target.environment}`];
  const running = busy(history);
  const now = history.find((d) => d.status === "running");

  // Alvo do deploy: a versão pendente escolhida (padrão: a última), pela última requisição dela. Roda tudo da primeira
  // pendente até ela, uma versão inteira por vez.
  const top = deployTo ?? pendingGroups.at(-1)?.last ?? null;
  const runGroups = pendingGroups.filter((g) => top !== null && g.last <= top);
  const toRun = runGroups.flatMap((g) => g.items);
  const blocked = toRun.filter((p) => p.blocked_reason);
  const topGroup = runGroups.at(-1);
  const current = target.current_release ?? (applied.length ? "sem versão" : null);
  const names = runGroups.length > NAMES_SHOWN ? `${runGroups.length} versões` : listNames(runGroups.map(groupName));
  const latest = appliedGroups[0];

  async function run(action: () => Promise<{ items: Deployment[] }>, what: string) {
    setMessage(null);
    try {
      const r = await action();
      const vs = listNames(r.items.map((d) => d.release_label ?? "sem versão"));
      setMessage({ kind: "ok", text: `${what} na fila: ${vs} (${plural(r.items.length, "requisição", "requisições")}).` });
      setDeployTo(null); setOverride(""); load();
    } catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); }
  }

  async function revert(releaseId: number) {
    setMessage(null);
    try { const r = await api.revertRelease(releaseId); navigate(`/requests/${r.id}`); }
    catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); setConfirmRevert(null); }
  }

  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to="/databases">Bancos</Link> / {target.client} / {target.environment}</span>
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
          {running && (
            <div className="deploying" role="status">
              {now && <DropDeploy label={now.release_label ?? `v${now.version_number}`} />}
              <div><strong>{now ? (now.kind === "rollback" ? "Desfazendo" : "Aplicando") + ` a ${now.release_label ?? `v${now.version_number}`}` : "Deploy na fila"}</strong>
                <span className="muted small">A tela atualiza sozinha.</span></div>
            </div>
          )}
          {error && <div className="alert warn" role="status">Não deu para atualizar: {error}{running ? " Tentando de novo…" : ""}</div>}
          {message && <div className={`alert ${message.kind}`}>{message.text}</div>}

          <ol className="timeline">
            {pendingList.shown.map((g) => {
              const inRun = top !== null && g.last <= top;
              const isTarget = g === topGroup;
              const name = groupName(g);
              const why = g.items.find((p) => p.blocked_reason)?.blocked_reason;
              return (
                <li key={g.key}>
                  <button type="button" className={`tl-row pending ${inRun ? "in-run" : ""}`} aria-pressed={isTarget}
                    aria-label={`Aplicar até a ${name}`} onClick={() => setDeployTo(g.last)}>
                    <span className={`tl-dot ${isTarget ? "target" : inRun ? "run" : ""}`} aria-hidden="true" />
                    <strong className="mono">{name}</strong>
                    <span>{g.jira && <code className="small">{g.jira}</code>} {plural(g.items.length, "requisição", "requisições")}</span>
                    <span className="tl-state">{isTarget ? "alvo · vai rodar" : inRun ? "vai rodar" : "fica pendente"}</span>
                    {why && <span className="tl-blocked small" title={why}>⏸ {why}</span>}
                  </button>
                  <ReleaseRequests items={g.items} />
                </li>
              );
            })}
            {pendingList.hidden > 0 && <li><ShowMore hidden={pendingList.hidden} step={STEP} what="pendentes mais antigas" onClick={pendingList.more} /></li>}
            <li className="tl-current" aria-label="Versão atual do banco">
              <span>VERSÃO ATUAL DO BANCO: {current ?? "nenhuma"}</span>
            </li>
            {appliedList.shown.map((g) => {
              const name = groupName(g);
              const a = g.items[0];
              return (
                <li key={g.key}>
                  <div className="tl-row applied">
                    <span className="tl-dot done" aria-hidden="true">✓</span>
                    <strong className="mono">{name}</strong>
                    <span>{g.jira && <code className="small">{g.jira}</code>} {plural(g.items.length, "requisição", "requisições")}</span>
                    <span className="tl-state muted small">aplicada {fmtTime(a.applied_at)}</span>
                    <span className="tl-action">
                      {a.reverted_by_release ? <span className="badge">revertida pela {a.reverted_by_release}</span>
                        : a.release_revert_request_id != null ? <Link to={`/requests/${a.release_revert_request_id}`}>reversão #{a.release_revert_request_id}</Link>
                        : isDba && g.releaseId != null && (confirmRevert === g.key ? (
                          <span className="row" style={{ gap: 6 }}>
                            <span className="small">Criar a reversão da {name} inteira?</span>
                            <button type="button" className="outline" onClick={() => revert(g.releaseId!)}>Criar</button>
                            <button type="button" onClick={() => setConfirmRevert(null)}>Cancelar</button>
                          </span>
                        ) : <button type="button" onClick={() => setConfirmRevert(g.key)} aria-label={`Reverter ${name}`}>Reverter…</button>)}
                    </span>
                  </div>
                  <ReleaseRequests items={g.items} />
                </li>
              );
            })}
            {appliedList.hidden > 0 && <li><ShowMore hidden={appliedList.hidden} step={STEP} what="aplicadas" onClick={appliedList.more} /></li>}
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
          {canDeploy && topGroup && (
            <section className="panel deploy-card" aria-label="Deploy">
              <p className="eyebrow">Deploy em {target.client}/{target.environment}</p>
              <div className="from-to mono"><span>{current ?? "—"}</span><span aria-hidden="true">→</span><strong>{groupName(topGroup)}</strong></div>
              <span>Aplica <strong>{names}</strong>{runGroups.length > NAMES_SHOWN ? <>, da {groupName(runGroups[0])} até a {groupName(topGroup)}</> : ` inteira${runGroups.length > 1 ? "s" : ""}`}: {plural(toRun.length, "requisição", "requisições")}, uma por vez, na ordem.</span>
              <details>
                <summary>Ver o SQL ({toRun.length})</summary>
                <div className="stack" style={{ paddingTop: 8 }}>
                  {toRun.map((p) => (
                    <div key={p.migration_id} className="stack" style={{ gap: 4 }}>
                      <strong className="mono small">{releaseName(p.release_label, p.jira_key, p.release_id)} · #{p.request_id} {p.title}</strong>
                      {p.generated_sql ? <SqlBlock sql={p.generated_sql} /> : <pre>(nenhum check gerou SQL para esta requisição)</pre>}
                    </div>
                  ))}
                </div>
              </details>
              {blocked.length > 0 ? (
                <div className="stack" style={{ gap: 8 }} aria-label="Fora da ordem">
                  <div className="alert warn small">
                    Fora da ordem de promoção: {blocked.map((p) => <div key={p.migration_id}>{releaseName(p.release_label, p.jira_key, p.release_id)} (#{p.request_id}): {p.blocked_reason}</div>)}
                    Aplique antes onde falta.
                  </div>
                  {isDba ? (
                    <>
                      <label className="small">Motivo para furar a ordem (fica no deploy)
                        <textarea aria-label="Motivo para furar a ordem" value={override} onChange={(e) => setOverride(e.target.value)} rows={2} /></label>
                      <HoldButton label={`Segure para furar a ordem e aplicar ${names}`} tone="danger"
                        disabled={running || !override.trim()}
                        onConfirm={() => run(() => api.deploy(id, top!, override.trim()), "Deploy")} />
                    </>
                  ) : <span className="muted small">Só um DBA pode furar a ordem.</span>}
                </div>
              ) : (
                <HoldButton label={`Segure para aplicar ${names}`} disabled={running}
                  onConfirm={() => run(() => api.deploy(id, top!), "Deploy")} />
              )}
            </section>
          )}
          {!topGroup && <section className="panel"><p className="eyebrow">Deploy</p><span className="muted">Nada pendente neste banco.</span></section>}

          <section className="panel">
            <p className="eyebrow">Reverter uma versão</p>
            <span className="muted small">
              "Reverter…" numa versão aplicada cria uma requisição nova com o SQL que desfaz a versão inteira (da última
              requisição para a primeira). Ela passa pelo check e pela aprovação, entra como patch da versão e é
              aplicada em todos os bancos na ordem.
            </span>
          </section>

          {canDeploy && latest && (
            <details className="panel emergency">
              <summary>Emergência: desfazer agora neste banco</summary>
              <div className="stack" style={{ paddingTop: 8 }}>
                <span className="small">
                  Roda o rollback da {groupName(latest)} inteira direto neste banco, sem requisição. Ela volta a ficar
                  pendente e o próximo deploy a aplica de novo, a menos que uma reversão entre antes.
                </span>
                <HoldButton label={`Desfazer a ${groupName(latest)} agora`} tone="danger" disabled={running}
                  onConfirm={() => run(() => api.rollback(id, appliedGroups[1]?.last ?? 0), "Rollback")} />
              </div>
            </details>
          )}
        </aside>
      </div>
      )}
    </>
  );
}

/** As requisições de uma versão, na ordem em que são aplicadas. */
function ReleaseRequests({ items }: { items: { migration_id: number; request_id: number; title: string; scope: string }[] }) {
  const { shown, hidden, more } = useShowMore(items, REQS_STEP);
  return (
    <ul className="tl-reqs">
      {shown.map((p) => (
        <li key={p.migration_id}><Link className="clamp" title={p.title} to={`/requests/${p.request_id}`}>#{p.request_id} {p.title}</Link> <code className="muted small">{p.scope}</code></li>
      ))}
      {hidden > 0 && <li><button type="button" className="linklike" onClick={more}>+ {hidden} {hidden === 1 ? "requisição" : "requisições"}</button></li>}
    </ul>
  );
}

function DeploymentView({ d }: { d: Deployment }) {
  return (
    <details className="stack">
      <summary className="row">
        <strong>#{d.id}</strong>
        <span className="badge">{d.kind === "rollback" ? "rollback" : "aplicar"}</span>
        <span>versão {d.release_label ?? "sem versão"}</span>
        <StatusBadge status={d.status} />
        <span className="muted small">por {d.executed_by.github_login} · {fmtTime(d.finished_at ?? d.started_at ?? d.created_at)}</span>
        {d.override_reason && <span className="badge warn" title={d.override_reason}>fora da ordem</span>}
      </summary>
      {d.override_reason && <div className="alert warn small" style={{ marginTop: 6 }}>Fora da ordem de promoção. Motivo: {d.override_reason}</div>}
      <pre style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{d.log ?? "Sem log ainda."}</pre>
    </details>
  );
}
