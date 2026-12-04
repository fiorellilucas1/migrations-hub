import type { ReactNode } from "react";
import type { CheckRun, RequestDetail } from "../types";
import { findingsOf, fmtHour, fmtTime, resultOf, stepTone, who } from "./CheckRunView";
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
    for (const c of [...m.check_runs].reverse()) {
      events.push({ key: `check-${c.id}`, at: c.created_at, order: order++, dot: c.status === "succeeded" ? "ok" : c.status === "failed" || c.status === "error" ? "bad" : "run",
        body: <CheckCard run={c} selected={selected?.id === c.id} onSelect={() => onSelect(c)} /> });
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

function CheckCard({ run, selected, onSelect }: { run: CheckRun; selected: boolean; onSelect: () => void }) {
  const steps = resultOf(run).steps ?? [];
  const n = findingsOf(run).length;
  return (
    <button type="button" className={`check-card ${selected ? "selected" : ""}`} aria-pressed={selected}
      aria-label={`Check #${run.id}`} onClick={onSelect}>
      <span className="row" style={{ gap: 6 }}><strong>Check #{run.id}</strong><StatusBadge status={run.status} /></span>
      <span className="step-bar" aria-hidden="true">
        {steps.length ? steps.map((s) => <span key={`${s.scope}-${s.name}`} className={`seg ${stepTone(s, run)}`}
          title={`${s.scope ? `${s.scope} · ` : ""}${s.name}: ${s.status}`} />)
          : <span className="seg na" style={{ flex: 6 }} />}
      </span>
      <span className="tl-meta">{who(run)} · {fmtHour(run.finished_at ?? run.created_at)}{n > 0 && ` · ${n} achado(s) do lint`}</span>
    </button>
  );
}
