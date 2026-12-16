import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { batchesOf, batchStatus, fmtTime, pickRun, resultOf } from "../components/CheckRunView";
import { DiffBlock, SqlBlock } from "../components/Code";
import { DecisionForm } from "../components/DecisionForm";
import { HoldButton } from "../components/HoldButton";
import { LiveCheck } from "../components/LiveCheck";
import { JiraCard } from "../components/jira/JiraCard";
import { RequestTimeline } from "../components/RequestTimeline";
import { StatusBadge } from "../components/StatusBadge";
import { StepsLog } from "../components/StepsLog";
import { Tabs, type Tab } from "../components/Tabs";
import { useSession } from "../session";
import { timeAgo } from "../time";
import { usePageTitle } from "../title";
import type { CheckRun, MigrationWithRuns, RequestDetail as Detail } from "../types";

const EDITABLE = ["generation_failed", "rejected", "awaiting_dba", "approved"];
const POLL_MS = 2000;

/** Enquanto algo está andando (geração, publicação ou check), a tela consulta de novo. */
const inProgress = (r: Detail) =>
  ["awaiting_publish", "awaiting_checks", "checking"].includes(r.status) ||
  r.migrations.some((m) => m.check_runs.some((c) => c.status === "queued" || c.status === "running"));

/**
 * Detalhe da requisição: a linha do tempo à esquerda (commits, checks, decisões, merge; clicar num check o
 * escolhe); no centro, o SQL/diff/arquivo numa caixa de altura fixa (rola por dentro) e, embaixo, os passos e o log
 * do check escolhido, recolhidos numa barra com o resumo; ações, a demanda do Jira e a decisão à direita.
 */
export function RequestDetail() {
  const id = Number(useParams().id);
  const { me } = useSession();
  const [req, setReq] = useState<Detail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [runId, setRunId] = useState<number | null>(null);
  const [asking, setAsking] = useState(false);   // do clique até o check novo aparecer

  // `tries` muda a cada resposta, boa ou ruim: uma falha passageira não para a atualização sozinha.
  const [tries, setTries] = useState(0);
  const load = useCallback(() => api.getRequest(id).then((r) => { setReq(r); setError(null); })
    .catch((e) => setError(e.message)).finally(() => setTries((n) => n + 1)), [id]);
  usePageTitle(req ? `#${req.id} ${req.title}` : null);
  useEffect(() => { load(); }, [load]);
  // Endereço do Jira, para o link da demanda (só quando a requisição tem uma).
  const [jiraBase, setJiraBase] = useState<string | null>(null);
  const hasJira = !!req?.jira;
  useEffect(() => {
    if (hasJira) api.jiraStatus().then((s) => setJiraBase(s.base_url)).catch(() => setJiraBase(null));
  }, [hasJira]);
  useEffect(() => {
    if (!req || !inProgress(req)) return;
    const t = setTimeout(load, POLL_MS);
    return () => clearTimeout(t);
  }, [req, load, tries]);

  if (error && !req) return <div className="alert bad">{error}</div>;
  if (!req) return <p className="muted">Carregando…</p>;

  const isRequester = me?.id === req.requester.id;
  const isDba = me?.role === "dba";
  const latest = req.migrations.find((m) => m.is_latest_commit);
  const canEdit = isRequester && !!me?.can_create && EDITABLE.includes(req.status);
  const dbaDecided = latest?.decisions.some((d) => d.origin === "dba");
  const canDecide = isDba && req.status === "awaiting_dba" && latest && !dbaDecided
    && latest.latest_check_status === "succeeded";

  // Check mostrado: o escolhido na lista, ou, na rodada mais recente do commit mais recente, o que reprovou (ou o
  // que está rodando).
  const allRuns = req.migrations.flatMap((m) => m.check_runs);
  const lastBatch = latest ? batchesOf(latest.check_runs)[0] : undefined;
  const run: CheckRun | null = allRuns.find((c) => c.id === runId) ?? (lastBatch ? pickRun(lastBatch) : null);
  // Com check na fila ou rodando a API recusa outro: o botão trava e mostra o andamento.
  const lastStatus = lastBatch && batchStatus(lastBatch);
  const checking = lastStatus === "running" ? "Rodando checks…" : lastStatus === "queued" || asking ? "Na fila…" : null;
  const runMigration = req.migrations.find((m) => m.check_runs.some((c) => c.id === run?.id)) ?? latest;
  const sql = (run && resultOf(run).generated_sql) ?? runMigration?.generated_sql ?? null;
  const diff = run ? resultOf(run).schema_diff : null;
  // Rollback: o SQL que o check guardou (rollback-count-sql, o mesmo que o desfazer e a reversão usam); no modo
  // SQL, antes do primeiro check, o rollback que a própria requisição trouxe.
  const rollback = (run && resultOf(run).rollback_sql)
    ?? (req.mode === "sql" ? (req.input as { rollback_sql?: string }).rollback_sql ?? null : null);
  const irreversible = (latest?.warnings ?? []).some((w) => w.rule === "irreversible");

  async function enterRelease() {
    setNotice(null);
    try { setReq(await api.merge(req!.id)); }
    catch (e) { setNotice((e as Error).message); }
  }

  async function testNow(m: MigrationWithRuns) {
    setNotice(null);
    setAsking(true);
    try { await api.testNow(m.id); await load(); }   // o check novo aparece na coluna e a tela passa a se atualizar sozinha
    catch (e) { setNotice((e as Error).message); }
    finally { setAsking(false); }
  }

  const tabs: Tab[] = [
    { id: "sql", label: "SQL do dry-run", content: sql ? <SqlBlock sql={sql} /> : <p className="muted">Nenhum check gerou SQL ainda.</p> },
    { id: "rollback", label: "Rollback", content: rollback
      ? <><p className="muted small">O SQL que desfaz esta migration: é o que o passo desfazer do check roda e o que a reversão da versão usa.</p><SqlBlock sql={rollback} /></>
      : <p className="muted">{req.mode === "guided" ? "O rollback aparece depois do primeiro check (o Liquibase gera a partir das operações)." : "Sem rollback."}</p> },
    { id: "diff", label: "Diff do schema", content: diff
      ? <><p className="muted small">Antes → depois de aplicar.</p><DiffBlock diff={diff} /></>
      : <p className="muted">Sem diff neste check.</p> },
    { id: "file", label: "Arquivo gerado", content: req.generated_file
      ? <><code className="muted small">{req.generated_file.file_path}</code><pre>{req.generated_file.content}</pre></>
      : <p className="muted">Nenhum arquivo gerado ainda.</p> },
  ];

  return (
    <>
      <div className="page-head">
        <span className="crumb"><Link to="/requests">Requisições</Link></span>
        <div className="row">
          <h1 className="clamp" title={req.title}>#{req.id} {req.title}</h1>
          <StatusBadge status={req.status} retesting={req.retesting} />
          {req.created_via === "mcp" && <span className="badge ai" title="Criada por um cliente de IA (MCP), no nome de quem pediu">via IA</span>}
          {irreversible && <span className="badge warn">irreversível</span>}
          <span className="badge">{req.scope}</span>
        </div>
        <span className="muted small">
          {req.requester.github_login} · {req.mode === "guided" ? "guiado" : "SQL"}
          {req.jira && <> · jira {jiraBase
            ? <a className="mono" href={`${jiraBase}/browse/${req.jira.key}`} target="_blank" rel="noopener noreferrer">{req.jira.key}</a>
            : <code>{req.jira.key}</code>}</>}
          {req.branch && <> · branch <code>{req.branch}</code></>}
          {latest && <> · commit <code>{latest.commit_sha.slice(0, 10)}</code></>}
          {latest?.pr_url?.startsWith("https://") && <> · <a href={latest.pr_url} target="_blank" rel="noopener noreferrer">Ver PR</a></>} · <span title={fmtTime(req.updated_at)}>atualizada {timeAgo(req.updated_at)}</span>
        </span>
      </div>

      <div className="req-layout">
        <RequestTimeline req={req} selected={run} onSelect={(c) => setRunId(c.id)}
          action={isDba && latest && latest.merged_at == null &&
            <button className={`block outline${checking ? " working" : ""}`} disabled={!!checking} onClick={() => testNow(latest)}>
              {checking ? <><span className="spinner" aria-hidden="true" />{checking}</> : "Rodar checks"}</button>} />

        <div className="stack" style={{ gap: 14 }}>
          {error && <div className="alert warn" role="status">Não deu para atualizar: {error}{inProgress(req) ? " Tentando de novo…" : ""}</div>}
          {notice && <div className="alert warn">{notice}</div>}
          {req.generation_error && <div className="alert bad"><strong>Falha na geração:</strong> {req.generation_error}</div>}
          {req.publish_error && <div className="alert warn"><strong>Erro ao publicar (o hub tenta de novo):</strong> {req.publish_error}</div>}
          {latest?.merged_at && (
            <div className="alert ok">
              {latest.release_label ? <>Mergeada na <strong>versão {latest.release_label}</strong></>
                : <>Mergeada na <strong>versão aberta{req.jira ? ` da ${req.jira.key}` : ""}</strong></>}
              {" "}(commit <code>{latest.merge_commit_sha?.slice(0, 10)}</code>).</div>
          )}
          {latest?.check_outdated && !inProgress(req) && ["awaiting_dba", "approved"].includes(req.status) && (
            <div className="alert warn">Check desatualizado: a main ou a versão da demanda mudou depois dele. Use "Rodar checks" para poder aprovar.</div>
          )}
          <LiveCheck run={run} runs={allRuns} />
          {inProgress(req) && run?.status !== "running" && run?.status !== "queued" && <p className="muted small">Atualizando sozinho enquanto o worker e o runner trabalham…</p>}
          <div className="req-center">
            <section className="panel"><Tabs label="Conteúdo da requisição" tabs={tabs} panelClassName="req-tab-body" /></section>
            <StepsLog run={run} />
          </div>
        </div>

        <aside className="actions" aria-label="Ações">
          {/* Só quem foi aprovada antes de a aprovação já pôr na versão fica em `approved`. */}
          {me?.can_approve && req.status === "approved" && (
            <HoldButton label="Segure para pôr na versão" disabled={latest?.check_outdated || latest?.latest_check_status !== "succeeded"}
              onConfirm={enterRelease} />
          )}
          {canEdit && <Link className="button block" to={`/requests/${req.id}/edit`}>Corrigir</Link>}
          {req.jira && <JiraCard jira={req.jira} baseUrl={jiraBase} />}

          {canDecide && latest && (
            <section className="panel">
              <p className="eyebrow">Decisão do DBA</p>
              <DecisionForm migrationId={latest.id} warnings={latest.warnings ?? []} onDone={load} ownRequest={isRequester && !me?.can_self_approve}
                outdated={latest.check_outdated} />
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

          {(["awaiting_dba", "approved"].includes(req.status) || latest?.merged_at) && (
            <section className="panel">
              <p className="eyebrow">Versão</p>
              <span className="muted">
                {latest?.release_label
                  ? <>Está na <Link to={`/versions/${latest.release_label}`}>versão {latest.release_label}</Link>. O deploy é feito na tela de <Link to="/databases">Bancos</Link>.</>
                  : latest?.merged_at
                    ? <>Na versão aberta{req.jira ? <> da <strong>{req.jira.key}</strong></> : ""}, junto com as outras requisições
                      da demanda. Vai para os bancos depois que alguém fechar a versão em <Link to="/versions?tab=preparo">Versões</Link>.</>
                    : req.jira
                      ? <>Aprovada, entra na hora na versão da demanda <strong>{req.jira.key}</strong> no escopo <code>{req.scope}</code>:
                        a aberta, junto com as outras requisições dela, ou um patch (1.2.1), se a versão já fechou.</>
                      : <>Sem demanda do Jira: aprovada, vira uma versão própria, já fechada, pendente nos bancos do escopo <code>{req.scope}</code>.</>}
              </span>
            </section>
          )}
        </aside>
      </div>

    </>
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
