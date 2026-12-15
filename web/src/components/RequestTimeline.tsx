import { useState, type ReactNode } from "react";
import type { CheckRun, RequestDetail } from "../types";
import { batchesOf, batchStatus, findingsOf, fmtHour, fmtTime, pickRun, resultOf, stepTone, who } from "./CheckRunView";
import { STEPS } from "./LiveCheck";
import { StatusBadge } from "./StatusBadge";

type Event = { key: string; at: string; order: number; dot: string; body: ReactNode };

/** Os eventos da requisição, do mais recente para o mais antigo: criada, commits, checks, decisões e merge. */
export function RequestTimeline({ req, selected, onSelect, action }: {
  req: RequestDetail;
  selected: CheckRun | null;
  onSelect: (run: CheckRun) => void;
  action?: ReactNode;
}) {
  const events: Event[] = [];
  let order = 0;
  events.push({ key: "created", at: req.created_at, order: order++, dot: "start", body: (
    <><span><strong>Criada</strong> por {req.requester.github_login}</span>
      <span className="tl-meta">{req.mode === "guided" ? "modo guiado" : "modo SQL"}
        {req.reverts_release && <> · reverte a versão {req.reverts_release.label}</>}
        {req.keeps_drift && <> · mantém o drift de {req.keeps_drift.target}</>} · {fmtTime(req.created_at)}</span></>
  ) });
  [...req.migrations].reverse().forEach((m, idx) => {   // a API manda do commit mais novo para o mais antigo
    events.push({ key: `commit-${m.id}`, at: m.created_at, order: order++, dot: "commit", body: (
      <><span>Commit <code className="tl-sha">{m.commit_sha.slice(0, 7)}</code>{m.is_latest_commit && <span className="muted small"> · mais recente</span>}</span>
        <span className="tl-meta">{idx === 0 ? (req.branch ? `branch ${req.branch} · ` : "") : "correção · "}{fmtTime(m.created_at)}</span></>
    ) });
    for (const b of [...batchesOf(m.check_runs)].reverse()) {   // uma rodada: um check por banco
      const st = batchStatus(b);
      events.push({ key: `batch-${b[0].batch}`, at: b[0].created_at, order: order++,
        dot: st === "succeeded" ? "ok" : st === "failed" || st === "error" ? "bad" : "run",
        body: b.length === 1 ? <CheckCard run={b[0]} selected={selected?.id === b[0].id} onSelect={() => onSelect(b[0])} />
          : <BatchCard batch={b} selected={selected} onSelect={onSelect} /> });
    }
    for (const d of m.decisions) {
      const ok = d.decision === "approved";
      events.push({ key: `decision-${d.id}`, at: d.created_at, order: order++, dot: ok ? "ok" : "bad", body: (
        <><span><strong className={ok ? "ok-text" : "bad-text"}>{ok ? "Aprovada" : "Reprovada"}</strong>{" "}
          {d.origin === "dba" ? <>por {d.user?.github_login}</> : "automaticamente"}</span>
          <span className="tl-meta">{fmtHour(d.created_at)} · {d.reason.split("\n")[0].slice(0, 120)}</span></>
      ) });
    }
    if (m.merged_at) {
      // Fechada no merge (patch ou sem demanda): um evento só. Fechada depois: o merge e o fechamento.
      const closedLater = !!m.release_closed_at && Date.parse(m.release_closed_at) - Date.parse(m.merged_at) > 1000;
      events.push({ key: `merge-${m.id}`, at: m.merged_at, order: order++, dot: "merge", body: (
        <><strong>{m.release_label && !closedLater ? <>Mergeada na versão {m.release_label}</>
          : <>Mergeada na versão aberta{req.jira ? ` da ${req.jira.key}` : ""}</>}</strong>
          <span className="tl-meta">commit <code className="tl-sha">{m.merge_commit_sha?.slice(0, 7)}</code> · {fmtTime(m.merged_at)}</span></>
      ) });
      if (closedLater && m.release_closed_at) {
        events.push({ key: `release-${m.id}`, at: m.release_closed_at, order: order++, dot: "merge", body: (
          <><strong>Versão {m.release_label} fechada</strong>
            <span className="tl-meta">vai para os bancos pelo deploy · {fmtTime(m.release_closed_at)}</span></>
        ) });
      }
    }
  });
  events.sort((a, b) => (b.at === a.at ? b.order - a.order : b.at.localeCompare(a.at)));

  return (
    <section className="panel timeline-panel" aria-label="Linha do tempo">
      {action}
      <p className="eyebrow">Linha do tempo</p>
      <ol className="req-timeline">
        {events.map((e) => (
          <li key={e.key}>
            <span className={`tl-mark ${e.dot}`} aria-hidden="true" />
            <div className="tl-body">{e.body}</div>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function StepBar({ runs, mini = false }: { runs: CheckRun[]; mini?: boolean }) {
  // Rodando, o resultado ainda não existe: os passos prontos vêm do andamento, e os que faltam ficam cinza.
  const segs = runs.flatMap((r) => {
    const done = (r.status === "running" ? r.progress : resultOf(r).steps) ?? [];
    const left = r.status === "running" ? STEPS.slice(done.length).map((name) => ({ name, status: "falta" })) : [];
    return [...done.map((st) => ({ r, name: st.name, status: st.status as string, tone: stepTone(st, r) as string })),
      ...left.map((st) => ({ r, ...st, tone: "na" }))];
  });
  return (
    <span className={`step-bar ${mini ? "mini" : ""}`} aria-hidden="true">
      {segs.length ? segs.map(({ r, name, status, tone }, i) => <span key={`${r.id}-${i}`} className={`seg ${tone}`}
        title={`${r.scope ? `${r.scope} · ` : ""}${name}: ${status}`} />)
        : <span className="seg na" style={{ flex: 6 }} />}
    </span>
  );
}

const lint = (n: number) => (n === 1 ? "1 achado do lint" : `${n} achados do lint`);
const RUN_MARK: Record<CheckRun["status"], [string, string]> = {
  succeeded: ["ok", "✓"], failed: ["bad", "✗"], error: ["bad", "✗"], running: ["run", "↻"], queued: ["na", "…"],
};

function CheckCard({ run, selected, onSelect }: { run: CheckRun; selected: boolean; onSelect: () => void }) {
  const n = findingsOf(run).length;
  return (
    <button type="button" className={`check-card ${selected ? "selected" : ""}`} aria-pressed={selected}
      aria-label={`Check #${run.id}`} onClick={onSelect}>
      <span className="check-card-head"><span className="check-card-title"><strong>Check #{run.id}</strong>{run.scope && <code>{run.scope}</code>}</span>
        <StatusBadge status={run.status} /></span>
      <StepBar runs={[run]} />
      <span className="tl-meta">{who(run)} · {fmtHour(run.finished_at ?? run.created_at)}{n > 0 && ` · ${lint(n)}`}</span>
    </button>
  );
}

/**
 * Uma rodada em mais de um banco: um cartão só, com o resumo (barrinha de todos, quantos passaram, onde está
 * rodando). "ver por banco" abre, dentro do cartão, uma linha por banco; clicar numa linha mostra os passos dele.
 */
function BatchCard({ batch, selected, onSelect }: { batch: CheckRun[]; selected: CheckRun | null; onSelect: (r: CheckRun) => void }) {
  const [open, setOpen] = useState(false);
  const st = batchStatus(batch);
  const ok = batch.filter((r) => r.status === "succeeded").length;
  const running = batch.find((r) => r.status === "running");
  const inside = batch.some((r) => r.id === selected?.id);
  const n = Math.max(...batch.map((r) => findingsOf(r).length));
  const label = `Checks #${batch[0].id}–${batch[batch.length - 1].id}`;
  // Nome curto de cada banco: na rodada de um cliente só, o ambiente; na de um ambiente só, o cliente.
  const parts = batch.map((r) => (r.scope ?? "").split(":"));
  const oneClient = parts.every((x) => x[0] === parts[0][0]);
  const oneEnv = parts.every((x) => x[1] === parts[0][1]);
  const short = (scope: string | null) => (!scope ? "—" : oneClient ? scope.split(":")[1] : oneEnv ? scope.split(":")[0] : scope);
  const where = oneClient && batch[0].scope ? ` de ${parts[0][0]}` : oneEnv && batch[0].scope ? ` de ${parts[0][1]}` : "";
  return (
    <div className={`check-card batch ${inside ? "selected" : ""}`}>
      <button type="button" className="batch-head" aria-pressed={inside} aria-label={label} onClick={() => onSelect(pickRun(batch))}>
        <span className="check-card-head"><span className="check-card-title"><strong>{label}</strong><span className="muted small">{batch.length} bancos{where}</span></span>
          <StatusBadge status={st} /></span>
        <StepBar runs={batch} />
        <span className="tl-meta">{who(batch[0])} · {fmtHour(batch[batch.length - 1].finished_at ?? batch[0].created_at)}
          {" · "}{ok}/{batch.length} passaram{running && <> · rodando em <code>{running.scope}</code></>}{n > 0 && ` · ${lint(n)}`}</span>
      </button>
      <button type="button" className="batch-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        <span aria-hidden="true">{open ? "▾" : "▸"}</span> {open ? "esconder bancos" : "ver por banco"}</button>
      {open && (
        <div className="batch-list" role="list" aria-label="Bancos da rodada">
          {batch.map((r) => {
            const [tone, mark] = RUN_MARK[r.status];
            const on = selected?.id === r.id;
            return (
              <div key={r.id} role="listitem">
                <button type="button" className={`batch-row ${on ? "on" : ""}`} aria-pressed={on} aria-label={`Check #${r.id}`}
                  title={`Check #${r.id}`} onClick={() => onSelect(r)}>
                  <span className={`cell-mark ${tone}`} aria-hidden="true">{mark}</span>
                  <code title={r.scope ?? undefined}>{short(r.scope)}</code>
                  <StepBar runs={[r]} mini />
                  <span className="muted small">{r.status === "queued" ? "na fila" : fmtHour(r.finished_at ?? r.started_at ?? r.created_at)}</span>
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
