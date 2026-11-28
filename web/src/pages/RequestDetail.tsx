import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { CheckRunView, fmtTime } from "../components/CheckRunView";
import { DecisionForm } from "../components/DecisionForm";
import { RequestForm, type FormValue } from "../components/RequestForm";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import type { MigrationWithRuns, RequestDetail as Detail } from "../types";

const EDITABLE = ["generation_failed", "rejected", "awaiting_dba", "approved"];
const POLL_MS = 2000;

/** Enquanto algo está andando (geração, publicação ou check), a tela consulta de novo. */
const inProgress = (r: Detail) =>
  ["awaiting_publish", "awaiting_checks", "checking"].includes(r.status) ||
  r.migrations.some((m) => m.check_runs.some((c) => c.status === "queued" || c.status === "running"));

export function RequestDetail() {
  const id = Number(useParams().id);
  const { me } = useSession();
  const [req, setReq] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => api.getRequest(id).then(setReq).catch((e) => setError(e.message)), [id]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!req || !inProgress(req)) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [req, load]);

  if (error) return <div className="alert bad">{error}</div>;
  if (!req) return <p className="muted">Carregando…</p>;

  const isRequester = me?.id === req.requester.id;
  const latest = req.migrations.find((m) => m.is_latest_commit);
  const canEdit = isRequester && EDITABLE.includes(req.status);
  const dbaDecided = latest?.decisions.some((d) => d.origin === "dba");
  const canDecide = me?.role === "dba" && req.status === "awaiting_dba" && latest && !dbaDecided
    && latest.latest_check_status === "succeeded";

  async function merge() {
    setNotice(null);
    try { setReq(await api.merge(req!.id)); }
    catch (e) { setNotice((e as Error).message); }
  }

  async function testNow(m: MigrationWithRuns) {
    setNotice(null);
    try { await api.testNow(m.id); setNotice("Check colocado na fila."); load(); }
    catch (e) { setNotice((e as Error).message); }
  }

  return (
    <>
      <section className="panel">
        <div className="row spread">
          <div className="stack" style={{ gap: 4 }}>
            <div className="row"><h1>#{req.id} {req.title}</h1><StatusBadge status={req.status} /></div>
            <span className="muted small">
              {req.requester.github_login} · {req.mode === "guided" ? "guiado" : "SQL"} · <code>{req.scope}</code>
              {req.branch && <> · branch <code>{req.branch}</code></>} · atualizada {fmtTime(req.updated_at)}
            </span>
          </div>
          <div className="row">
            {canEdit && !editing && <button onClick={() => setEditing(true)}>Corrigir</button>}
            {me?.role === "dba" && latest && <button onClick={() => testNow(latest)}>Testar agora</button>}
            {me?.role === "dba" && req.status === "approved" && <button className="primary" onClick={merge}>Fazer merge</button>}
          </div>
        </div>
        {notice && <div className="alert warn">{notice}</div>}
        {req.generation_error && <div className="alert bad"><strong>Falha na geração:</strong> {req.generation_error}</div>}
        {req.publish_error && <div className="alert warn"><strong>Erro ao publicar (o hub tenta de novo):</strong> {req.publish_error}</div>}
        {latest?.version_number != null && (
          <div className="alert ok">Mergeada como <strong>versão {latest.version_number}</strong> (commit <code>{latest.merge_commit_sha?.slice(0, 10)}</code>).</div>
        )}
        {latest?.check_outdated && (
          <div className="alert warn">Check desatualizado: houve merge depois do último check. Rode "Testar agora" antes de decidir.</div>
        )}
        {inProgress(req) && <p className="muted small">Atualizando sozinho enquanto o worker e o runner trabalham…</p>}
      </section>

      {editing && (
        <section className="panel">
          <div className="row spread"><h2>Corrigir</h2><button onClick={() => setEditing(false)}>Cancelar</button></div>
          <p className="muted small">A correção gera um commit novo e invalida a aprovação anterior.</p>
          <RequestForm editing initial={{ title: req.title, scope: req.scope, mode: req.mode, input: req.input } as FormValue}
            submitLabel="Salvar correção"
            onSubmit={async (b) => {
              const r = await api.updateRequest(req.id, { title: b.title, scope: b.scope, input: b.input });
              setReq(r); setEditing(false);
            }} />
        </section>
      )}

      {canDecide && latest && (
        <section className="panel">
          <h2>Decisão do DBA</h2>
          <DecisionForm migrationId={latest.id} warnings={latest.warnings ?? []} onDone={load} />
        </section>
      )}

      {req.generated_file && (
        <section className="panel">
          <h2>Arquivo gerado</h2>
          <code className="muted small">{req.generated_file.file_path}</code>
          <pre>{req.generated_file.content}</pre>
        </section>
      )}

      {req.migrations.map((m) => (
        <section className="panel" key={m.id}>
          <div className="row spread">
            <h2>Commit <code>{m.commit_sha.slice(0, 10)}</code> {m.is_latest_commit ? <span className="badge run">mais recente</span> : <span className="badge">antigo</span>}</h2>
            <span className="muted small">migration #{m.id} · <code>{m.changeset_id}</code>{m.version_number != null && <> · versão {m.version_number}</>}</span>
          </div>
          {m.decisions.length > 0 && (
            <div className="stack">
              <h3>Decisões</h3>
              {m.decisions.map((d) => (
                <div key={d.id} className={`alert ${d.decision === "approved" ? "ok" : "bad"}`}>
                  <strong>{d.decision === "approved" ? "Aprovada" : "Reprovada"}</strong>{" "}
                  {d.origin === "dba" ? `por ${d.user?.github_login}` : `automaticamente (check #${d.check_run_id})`} — {d.reason}
                </div>
              ))}
            </div>
          )}
          <div className="stack">
            <h3>Checks</h3>
            {m.check_runs.length === 0 && <p className="muted">Nenhum check ainda.</p>}
            {m.check_runs.map((c, i) => <CheckRunView key={c.id} run={c} open={i === 0 && m.is_latest_commit} />)}
          </div>
        </section>
      ))}

      <p><Link to="/">← Voltar para a lista</Link></p>
    </>
  );
}
