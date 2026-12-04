import { useState, type ReactNode } from "react";
import type { CheckRun, RequestDetail } from "../types";
import { batchesOf, batchStatus, findingsOf, fmtHour, fmtTime, pickRun, resultOf, stepTone, who } from "./CheckRunView";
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
        {req.reverts_version != null && <> · reverte a v{req.reverts_version}</>} · {fmtTime(req.created_at)}</span></>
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
    if (m.version_number != null && m.merged_at) {
      events.push({ key: `merge-${m.id}`, at: m.merged_at, order: order++, dot: "merge", body: (
        <><strong>Mergeada como v{m.version_number}</strong>
          <span className="tl-meta">commit <code className="tl-sha">{m.merge_commit_sha?.slice(0, 7)}</code> · {fmtTime(m.merged_at)}</span></>
      ) });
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

function StepBar({ runs }: { runs: CheckRun[] }) {
  const segs = runs.flatMap((r) => (resultOf(r).steps ?? []).map((st, i) => ({ r, st, i })));
  return (
    <span className="step-bar" aria-hidden="true">
      {segs.length ? segs.map(({ r, st, i }) => <span key={`${r.id}-${i}`} className={`seg ${stepTone(st, r)}`}
        title={`${r.scope ? `${r.scope} · ` : ""}${st.name}: ${st.status}`} />)
        : <span className="seg na" style={{ flex: 6 }} />}
    </span>
  );
}

function CheckCard({ run, selected, onSelect, nested = false }: { run: CheckRun; selected: boolean; onSelect: () => void; nested?: boolean }) {
  const n = findingsOf(run).length;
  return (
    <button type="button" className={`check-card ${selected ? "selected" : ""} ${nested ? "nested" : ""}`} aria-pressed={selected}
      aria-label={`Check #${run.id}`} onClick={onSelect}>
      <span className="row" style={{ gap: 6 }}><strong>Check #{run.id}</strong>{run.scope && <code className="small">{run.scope}</code>}
        <StatusBadge status={run.status} /></span>
      <StepBar runs={[run]} />
      <span className="tl-meta">{nested ? fmtHour(run.finished_at ?? run.started_at ?? run.created_at)
        : `${who(run)} · ${fmtHour(run.finished_at ?? run.created_at)}`}{n > 0 && ` · ${n} achado(s) do lint`}</span>
    </button>
  );
}

/** Uma rodada em mais de um banco: o resumo (barrinha de todos, quantos passaram) e, ao expandir, um check por banco. */
function BatchCard({ batch, selected, onSelect }: { batch: CheckRun[]; selected: CheckRun | null; onSelect: (r: CheckRun) => void }) {
  const [open, setOpen] = useState(false);
  const st = batchStatus(batch);
  const ok = batch.filter((r) => r.status === "succeeded").length;
  const running = batch.find((r) => r.status === "running");
  const inside = batch.some((r) => r.id === selected?.id);
  const label = `Checks #${batch[0].id}–${batch[batch.length - 1].id}`;
  return (
    <div className={`check-batch ${inside ? "selected" : ""}`}>
      <button type="button" className={`check-card ${inside && !open ? "selected" : ""}`} aria-pressed={inside}
        aria-label={label} onClick={() => onSelect(pickRun(batch))}>
        <span className="row" style={{ gap: 6 }}><strong>{label}</strong><span className="muted small">{batch.length} bancos</span>
          <StatusBadge status={st} /></span>
        <StepBar runs={batch} />
        <span className="tl-meta">{who(batch[0])} · {ok}/{batch.length} passaram
          {running ? <> · rodando em <code>{running.scope}</code></> : ` · ${fmtHour(batch[batch.length - 1].finished_at ?? batch[0].created_at)}`}</span>
      </button>
      <button type="button" className="linklike small batch-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? "recolher checks" : "expandir checks"}</button>
      {open && (
        <div className="stack batch-runs" style={{ gap: 6 }}>
          {batch.map((r) => <CheckCard key={r.id} run={r} nested selected={selected?.id === r.id} onSelect={() => onSelect(r)} />)}
        </div>
      )}
    </div>
  );
}
