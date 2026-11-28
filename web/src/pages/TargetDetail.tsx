import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { fmtTime } from "../components/CheckRunView";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import type { AppliedMigration, Deployment, PendingVersion, TargetDatabase } from "../types";

const POLL_MS = 2000;
const busy = (h: Deployment[]) => h.some((d) => d.status === "queued" || d.status === "running");

/** Um banco de destino: versão atual, aplicar até N (com prévia), voltar até N e o histórico com o log. */
export function TargetDetail() {
  const id = Number(useParams().id);
  const { me } = useSession();
  const [target, setTarget] = useState<TargetDatabase | null>(null);
  const [applied, setApplied] = useState<AppliedMigration[]>([]);
  const [pending, setPending] = useState<PendingVersion[]>([]);
  const [history, setHistory] = useState<Deployment[]>([]);
  const [error, setError] = useState<string | null>(null);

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

  return (
    <>
      <section className="panel">
        <div className="row">
          <h1>{target.client}/{target.environment}</h1>
          <span className={`badge ${target.environment === "prod" ? "warn" : ""}`}>{target.environment}</span>
        </div>
        <div className="row muted">
          <span>Versão atual: <strong>{target.current_version ?? "nenhuma"}</strong></span>
          <span>Pendentes: <strong>{target.pending_count}</strong></span>
        </div>
        {running && <p className="muted small">Há deploy na fila ou rodando neste banco; a tela atualiza sozinha.</p>}
      </section>

      {isDba && <DeployPanel targetId={id} pending={pending} disabled={running} onDone={load} />}
      {isDba && <RollbackPanel targetId={id} applied={applied} disabled={running} onDone={load} />}

      <section className="panel">
        <h2>Versões aplicadas</h2>
        <table>
          <thead><tr><th>Versão</th><th>Escopo</th><th>Aplicada em</th></tr></thead>
          <tbody>
            {applied.map((a) => (
              <tr key={a.migration_id}>
                <td className="num">{a.version_number}</td><td><code>{a.scope}</code></td>
                <td className="muted small">{fmtTime(a.applied_at)}</td>
              </tr>
            ))}
            {!applied.length && <tr><td colSpan={3} className="muted">Nada aplicado pelo hub neste banco.</td></tr>}
          </tbody>
        </table>
      </section>

      <section className="panel">
        <h2>Histórico</h2>
        {!history.length && <p className="muted">Nenhum deploy ainda.</p>}
        {history.map((d) => <DeploymentView key={d.id} d={d} />)}
      </section>

      <p><Link to="/databases">← Voltar para os bancos</Link></p>
    </>
  );
}

function DeployPanel({ targetId, pending, disabled, onDone }:
  { targetId: number; pending: PendingVersion[]; disabled: boolean; onDone: () => void }) {
  const [to, setTo] = useState<number | null>(null);
  const [message, setMessage] = useState<{ kind: "ok" | "bad"; text: string } | null>(null);
  const top = to ?? pending.at(-1)?.version_number ?? null;
  const preview = pending.filter((p) => top !== null && p.version_number <= top);

  async function submit() {
    setMessage(null);
    try {
      const r = await api.deploy(targetId, top!);
      setMessage({ kind: "ok", text: `${r.items.length} versão(ões) na fila: ${r.items.map((d) => d.version_number).join(", ")}.` });
      setTo(null); onDone();
    } catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); }
  }

  return (
    <section className="panel">
      <h2>Aplicar</h2>
      {!pending.length ? <p className="muted">Nada pendente neste banco.</p> : (
        <>
          <label className="inline">
            Aplicar até a versão
            <select aria-label="Aplicar até a versão" value={top ?? ""} onChange={(e) => setTo(Number(e.target.value))}>
              {pending.map((p) => <option key={p.version_number} value={p.version_number}>{p.version_number}</option>)}
            </select>
          </label>
          <div className="stack">
            <h3>Prévia: vai rodar, nesta ordem</h3>
            {preview.map((p) => (
              <details key={p.version_number}>
                <summary>Versão {p.version_number}: <Link to={`/requests/${p.request_id}`}>#{p.request_id} {p.title}</Link> <code className="muted">{p.scope}</code></summary>
                <pre style={{ marginTop: 6 }}>{p.generated_sql ?? "(nenhum check gerou SQL para esta versão)"}</pre>
              </details>
            ))}
          </div>
          <div><button className="primary" disabled={disabled || top === null} onClick={submit}>Aplicar até a versão {top}</button></div>
        </>
      )}
      {message && <div className={`alert ${message.kind}`}>{message.text}</div>}
    </section>
  );
}

function RollbackPanel({ targetId, applied, disabled, onDone }:
  { targetId: number; applied: AppliedMigration[]; disabled: boolean; onDone: () => void }) {
  // applied vem da maior versão para a menor; dá para voltar para qualquer versão abaixo da atual, ou 0.
  const options = [...applied.slice(1).map((a) => a.version_number), 0];
  const [to, setTo] = useState<number | null>(null);
  const [message, setMessage] = useState<{ kind: "ok" | "bad"; text: string } | null>(null);
  const target = to ?? options[0];
  const undo = applied.filter((a) => a.version_number > target);

  async function submit() {
    setMessage(null);
    try {
      const r = await api.rollback(targetId, target);
      setMessage({ kind: "ok", text: `${r.items.length} rollback(s) na fila: ${r.items.map((d) => d.version_number).join(", ")}.` });
      setTo(null); onDone();
    } catch (e) { setMessage({ kind: "bad", text: (e as Error).message }); }
  }

  return (
    <section className="panel">
      <h2>Voltar</h2>
      {!applied.length ? <p className="muted">Nada aplicado para desfazer.</p> : (
        <>
          <label className="inline">
            Voltar até a versão
            <select aria-label="Voltar até a versão" value={target} onChange={(e) => setTo(Number(e.target.value))}>
              {options.map((v) => <option key={v} value={v}>{v === 0 ? "0 (desfaz tudo)" : v}</option>)}
            </select>
          </label>
          <p className="muted small">
            Vai desfazer, nesta ordem: {undo.map((a) => a.version_number).join(", ")}. O rollback recria a estrutura,
            mas não os dados que uma versão apagou.
          </p>
          <div><button className="danger" disabled={disabled} onClick={submit}>Voltar até a versão {target}</button></div>
        </>
      )}
      {message && <div className={`alert ${message.kind}`}>{message.text}</div>}
    </section>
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
