import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { SqlBlock } from "../components/Code";
import { fmtTime } from "../components/CheckRunView";
import { HoldButton } from "../components/HoldButton";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import type { AppliedMigration, Deployment, PendingVersion, TargetDatabase } from "../types";

const POLL_MS = 2000;
const busy = (h: Deployment[]) => h.some((d) => d.status === "queued" || d.status === "running");
type Msg = { kind: "ok" | "bad"; text: string } | null;

/**
 * Um banco de destino em 3 colunas: versões aplicadas à esquerda; prévia do que vai rodar e histórico
 * no centro; aplicar até N e voltar até N (segurando o botão) à direita.
 */
export function TargetDetail() {
  const id = Number(useParams().id);
  const { me } = useSession();
  const [target, setTarget] = useState<TargetDatabase | null>(null);
  const [applied, setApplied] = useState<AppliedMigration[]>([]);
  const [pending, setPending] = useState<PendingVersion[]>([]);
  const [history, setHistory] = useState<Deployment[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [deployTo, setDeployTo] = useState<number | null>(null);
  const [rollbackTo, setRollbackTo] = useState<number | null>(null);
  const [message, setMessage] = useState<Msg>(null);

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
  const running = busy(history);

  // Aplicar: até a versão escolhida (padrão: a última pendente). A prévia mostra só até ela.
  const top = deployTo ?? pending.at(-1)?.version_number ?? null;
  const preview = pending.filter((p) => top !== null && p.version_number <= top);
  // Voltar: applied vem da maior para a menor; dá para voltar para qualquer versão abaixo da atual, ou 0.
  const backOptions = [...applied.slice(1).map((a) => a.version_number), 0];
  const back = rollbackTo ?? backOptions[0];
  const undo = applied.filter((a) => a.version_number > back);

  async function run(action: () => Promise<{ items: Deployment[] }>, what: string) {
    setMessage(null);
    try {
      const r = await action();
      setMessage({ kind: "ok", text: `${r.items.length} ${what} na fila: ${r.items.map((d) => d.version_number).join(", ")}.` });
      setDeployTo(null); setRollbackTo(null); load();
    } catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); }
  }

  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to="/databases">bancos</Link> / {target.client} / {target.environment}</span>
        <div className="row">
          <h1>{target.client}/{target.environment}</h1>
          <span className={`badge ${target.environment === "prod" ? "env-prod" : ""}`}>{target.environment}</span>
        </div>
        <span className="muted small">
          Versão atual: <strong>{target.current_version ?? "nenhuma"}</strong> · Pendentes: <strong>{target.pending_count}</strong>
        </span>
      </div>

      <div className="layout3">
        <section className="panel">
          <h2>Versões aplicadas</h2>
          {!applied.length ? <p className="muted">Nada aplicado pelo hub neste banco.</p> : (
            <ol className="steplist">
              {applied.map((a) => (
                <li key={a.migration_id}>
                  <span className="mark" aria-hidden="true">✓</span>
                  <span>v{a.version_number}</span><span className="muted">{a.scope}</span>
                  <span className="end small">{fmtTime(a.applied_at)}</span>
                </li>
              ))}
            </ol>
          )}
        </section>

        <div className="stack" style={{ gap: 14 }}>
          {running && <p className="muted small">Há deploy na fila ou rodando neste banco; a tela atualiza sozinha.</p>}
          {message && <div className={`alert ${message.kind}`}>{message.text}</div>}
          <section className="panel">
            <div className="row spread">
              <h2 style={{ margin: 0 }}>Prévia: vai rodar, nesta ordem</h2>
              {pending.length > 0 && (
                <label className="inline">
                  Aplicar até
                  <select aria-label="Aplicar até a versão" value={top ?? ""} onChange={(e) => setDeployTo(Number(e.target.value))}>
                    {pending.map((p) => <option key={p.version_number} value={p.version_number}>{p.version_number}</option>)}
                  </select>
                </label>
              )}
            </div>
            {!pending.length && <p className="muted">Nada pendente neste banco.</p>}
            {preview.map((p) => (
              <div key={p.version_number} className="stack" style={{ gap: 6 }}>
                <div className="row" style={{ gap: 8 }}>
                  <strong className="mono">v{p.version_number}</strong>
                  <Link to={`/requests/${p.request_id}`}>#{p.request_id} {p.title}</Link>
                  <code className="muted small">{p.scope}</code>
                </div>
                {p.generated_sql ? <SqlBlock sql={p.generated_sql} /> : <pre>(nenhum check gerou SQL para esta versão)</pre>}
              </div>
            ))}
          </section>

          <section className="panel">
            <h2>Histórico</h2>
            {!history.length && <p className="muted">Nenhum deploy ainda.</p>}
            {history.map((d) => <DeploymentView key={d.id} d={d} />)}
          </section>
        </div>

        {isDba && (
          <aside className="actions" aria-label="Ações">
            {pending.length > 0 && top !== null && (
              <div className="stack" style={{ gap: 6 }}>
                <HoldButton label="Fazer deploy" disabled={running}
                  onConfirm={() => run(() => api.deploy(id, top), "versão(ões)")} />
                <span className="muted small">Segure para confirmar. Até a versão {top}: roda {preview.map((p) => `v${p.version_number}`).join(", ")}, uma por vez.</span>
              </div>
            )}
            <section className="panel">
              <p className="eyebrow">Voltar</p>
              {!applied.length ? <p className="muted">Nada aplicado para desfazer.</p> : (
                <>
                  <label className="inline">
                    Voltar até
                    <select aria-label="Voltar até a versão" value={back} onChange={(e) => setRollbackTo(Number(e.target.value))}>
                      {backOptions.map((v) => <option key={v} value={v}>{v === 0 ? "0 (desfaz tudo)" : v}</option>)}
                    </select>
                  </label>
                  <p className="muted small" style={{ margin: 0 }}>
                    Vai desfazer, nesta ordem: {undo.map((a) => a.version_number).join(", ")}. O rollback recria a estrutura,
                    mas não os dados que uma versão apagou.
                  </p>
                  <HoldButton label={`Voltar até a versão ${back}`} tone="danger" disabled={running}
                    onConfirm={() => run(() => api.rollback(id, back), "rollback(s)")} />
                </>
              )}
            </section>
          </aside>
        )}
      </div>

      <p><Link to="/databases">← Voltar para os bancos</Link></p>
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
      </summary>
      <pre style={{ marginTop: 6, whiteSpace: "pre-wrap" }}>{d.log ?? "Sem log ainda."}</pre>
    </details>
  );
}
