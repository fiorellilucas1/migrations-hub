import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { CheckPanel, Findings, findingsOf, fmtTime, resultOf } from "../components/CheckRunView";
import { DiffBlock, SqlBlock } from "../components/Code";
import { DecisionForm } from "../components/DecisionForm";
import { HoldButton } from "../components/HoldButton";
import { RunnerLog } from "../components/RunnerLog";
import { RequestForm, type FormValue } from "../components/RequestForm";
import { StatusBadge } from "../components/StatusBadge";
import { Tabs, type Tab } from "../components/Tabs";
import { useSession } from "../session";
import type { CheckRun, MigrationWithRuns, RequestDetail as Detail } from "../types";

const EDITABLE = ["generation_failed", "rejected", "awaiting_dba", "approved"];
const POLL_MS = 2000;

/** Enquanto algo está andando (geração, publicação ou check), a tela consulta de novo. */
const inProgress = (r: Detail) =>
  ["awaiting_publish", "awaiting_checks", "checking"].includes(r.status) ||
  r.migrations.some((m) => m.check_runs.some((c) => c.status === "queued" || c.status === "running"));

/**
 * Detalhe da requisição em 3 colunas: o check à esquerda; avisos e abas (SQL, diff, arquivo, commits)
 * no centro; ações, decisão e o que acontece depois do merge à direita.
 */
export function RequestDetail() {
  const id = Number(useParams().id);
  const { me } = useSession();
  const [req, setReq] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [runId, setRunId] = useState<number | null>(null);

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
  const isDba = me?.role === "dba";
  const latest = req.migrations.find((m) => m.is_latest_commit);
  const canEdit = isRequester && EDITABLE.includes(req.status);
  const dbaDecided = latest?.decisions.some((d) => d.origin === "dba");
  const canDecide = isDba && req.status === "awaiting_dba" && latest && !dbaDecided
    && latest.latest_check_status === "succeeded";

  // Check mostrado: o escolhido na lista, ou o mais recente do commit mais recente.
  const allRuns = req.migrations.flatMap((m) => m.check_runs);
  const run: CheckRun | null = allRuns.find((c) => c.id === runId) ?? latest?.check_runs[0] ?? null;
  const runMigration = req.migrations.find((m) => m.check_runs.some((c) => c.id === run?.id)) ?? latest;
  const sql = (run && resultOf(run).generated_sql) ?? runMigration?.generated_sql ?? null;
  const diff = run ? resultOf(run).schema_diff : null;
  const irreversible = (latest?.warnings ?? []).some((w) => w.rule === "irreversible");

  async function merge() {
    setNotice(null);
    try { setReq(await api.merge(req!.id)); }
    catch (e) { setNotice((e as Error).message); }
  }

  async function testNow(m: MigrationWithRuns) {
    setNotice(null);
    try { await api.testNow(m.id); load(); }   // o check novo aparece na coluna e a tela passa a se atualizar sozinha
    catch (e) { setNotice((e as Error).message); }
  }

  const tabs: Tab[] = [
    { id: "sql", label: "SQL do dry-run", content: sql ? <SqlBlock sql={sql} /> : <p className="muted">Nenhum check gerou SQL ainda.</p> },
    { id: "diff", label: "Diff do schema", content: diff
      ? <><p className="muted small">Antes → depois de aplicar.</p><DiffBlock diff={diff} /></>
      : <p className="muted">Sem diff neste check.</p> },
    { id: "file", label: "Arquivo gerado", content: req.generated_file
      ? <><code className="muted small">{req.generated_file.file_path}</code><pre>{req.generated_file.content}</pre></>
      : <p className="muted">Nenhum arquivo gerado ainda.</p> },
    { id: "commits", label: `Commits · ${req.migrations.length}`, content: <Commits migrations={req.migrations} onSelect={(c) => setRunId(c.id)} /> },
  ];

  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to="/">requisições</Link> / #{req.id}</span>
        <div className="row">
          <h1>#{req.id} {req.title}</h1>
          <StatusBadge status={req.status} />
          {irreversible && <span className="badge bad">irreversível</span>}
          <span className="badge">{req.scope}</span>
        </div>
        <span className="muted small">
          {req.requester.github_login} · {req.mode === "guided" ? "guiado" : "SQL"}
          {req.branch && <> · branch <code>{req.branch}</code></>}
          {latest && <> · commit <code>{latest.commit_sha.slice(0, 10)}</code></>} · atualizada {fmtTime(req.updated_at)}
        </span>
      </div>

      <div className="layout3">
        <CheckPanel runs={latest?.check_runs ?? []} selected={run} onSelect={(c) => setRunId(c.id)}
          action={isDba && latest && <button className="block outline" onClick={() => testNow(latest)}>Rodar checks</button>} />

        <div className="stack" style={{ gap: 14 }}>
          {notice && <div className="alert warn">{notice}</div>}
          {req.generation_error && <div className="alert bad"><strong>Falha na geração:</strong> {req.generation_error}</div>}
          {req.publish_error && <div className="alert warn"><strong>Erro ao publicar (o hub tenta de novo):</strong> {req.publish_error}</div>}
          {latest?.version_number != null && (
            <div className="alert ok">Mergeada como <strong>versão {latest.version_number}</strong> (commit <code>{latest.merge_commit_sha?.slice(0, 10)}</code>).</div>
          )}
          {latest?.check_outdated && (
            <div className="alert warn">Check desatualizado: houve merge depois do último check. Use "Rodar checks" antes de decidir.</div>
          )}
          {inProgress(req) && <p className="muted small">Atualizando sozinho enquanto o worker e o runner trabalham…</p>}
          <Findings items={findingsOf(run)} />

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

          <div className="center-split">
            <section className="panel"><Tabs label="Conteúdo da requisição" tabs={tabs} /></section>
            <section className="panel" aria-label="Log do runner">
              <div className="row spread">
                <h2 style={{ margin: 0 }}>Log do runner</h2>
                {run && <span className="muted small">check #{run.id}</span>}
              </div>
              <RunnerLog run={run} />
            </section>
          </div>
        </div>

        <aside className="actions" aria-label="Ações">
          {isDba && req.status === "approved" && <HoldButton label="Segure para fazer merge" onConfirm={merge} />}
          {canEdit && !editing && <button className="block" onClick={() => setEditing(true)}>Corrigir</button>}

          {canDecide && latest && (
            <section className="panel">
              <p className="eyebrow">Decisão do DBA</p>
              <DecisionForm migrationId={latest.id} warnings={latest.warnings ?? []} onDone={load} ownRequest={isRequester} />
            </section>
          )}

          {latest && latest.decisions.length > 0 && (
            <section className="panel">
              <p className="eyebrow">Histórico de decisões</p>
              {latest.decisions.map((d) => (
                <div key={d.id} className="stack" style={{ gap: 2 }}>
                  <span>
                    <strong style={{ color: d.decision === "approved" ? "var(--ok)" : "var(--bad)" }}>{d.decision === "approved" ? "Aprovada" : "Reprovada"}</strong>{" "}
                    {d.origin === "dba" ? `por ${d.user?.github_login}` : `automaticamente (check #${d.check_run_id})`}
                  </span>
                  <Reason text={d.reason} />
                  <span className="muted small">{fmtTime(d.created_at)}</span>
                </div>
              ))}
            </section>
          )}

          {(req.status === "approved" || latest?.version_number != null) && (
            <section className="panel">
              <p className="eyebrow">Depois do merge</p>
              <span className="muted">
                {latest?.version_number != null
                  ? <>É a <strong>versão {latest.version_number}</strong>. O deploy é feito na tela de <Link to="/databases">Bancos</Link>.</>
                  : <>Ganha o próximo número de versão e fica pendente nos bancos do escopo <code>{req.scope}</code>.</>}
              </span>
            </section>
          )}
        </aside>
      </div>

      <p><Link to="/">← Voltar para a lista</Link></p>
    </>
  );
}

/** Aba Commits: cada commit da requisição, as decisões e os checks dele. */
function Commits({ migrations, onSelect }: { migrations: MigrationWithRuns[]; onSelect: (c: CheckRun) => void }) {
  return (
    <div className="stack" style={{ gap: 14 }}>
      {migrations.map((m) => (
        <div key={m.id} className="stack" style={{ gap: 6, borderBottom: "1px solid var(--line-soft)", paddingBottom: 12 }}>
          <div className="row">
            <code>{m.commit_sha.slice(0, 10)}</code>
            {m.is_latest_commit ? <span className="badge run">mais recente</span> : <span className="badge">antigo</span>}
            <span className="muted small">migration #{m.id} · <code>{m.changeset_id}</code>{m.version_number != null && <> · versão {m.version_number}</>}</span>
          </div>
          {m.decisions.map((d) => (
            <span key={d.id} className="small">
              {d.decision === "approved" ? "Aprovada" : "Reprovada"} {d.origin === "dba" ? `por ${d.user?.github_login}` : "automaticamente"}: {d.reason}
            </span>
          ))}
          <div className="row small">
            {m.check_runs.length === 0 && <span className="muted">Nenhum check.</span>}
            {m.check_runs.map((c) => (
              <button key={c.id} type="button" onClick={() => onSelect(c)} aria-label={`Ver check #${c.id}`}>
                #{c.id} <StatusBadge status={c.status} />
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Motivo da decisão: só a primeira linha; o resto (motivos antigos traziam o diff inteiro) fica recolhido. */
function Reason({ text }: { text: string }) {
  const [first, ...rest] = text.split("\n");
  const short = first.length > 220 ? first.slice(0, 217) + "…" : first;
  if (!rest.length && short === first) return <span className="muted small">{first}</span>;
  return (
    <details className="small">
      <summary className="muted">{short}</summary>
      <pre style={{ marginTop: 6, whiteSpace: "pre-wrap", maxHeight: 260, overflow: "auto" }}>{text}</pre>
    </details>
  );
}
