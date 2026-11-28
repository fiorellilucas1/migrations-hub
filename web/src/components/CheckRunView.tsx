import type { CheckResult, CheckRun, LintFinding } from "../types";
import { StatusBadge } from "./StatusBadge";

const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("pt-BR") : "—");

export function Findings({ items }: { items: LintFinding[] }) {
  if (!items.length) return null;
  return (
    <ul className="stack" style={{ margin: 0, paddingLeft: 18 }}>
      {items.map((f, i) => (
        <li key={i}>
          <span className={`badge ${f.level === "error" ? "bad" : "warn"}`}>{f.rule}</span>{" "}
          {f.message} <code className="muted">{f.statement}</code>
        </li>
      ))}
    </ul>
  );
}

/** Um check do runner: quem disparou, cada passo, avisos, SQL e diff. */
export function CheckRunView({ run, open = false }: { run: CheckRun; open?: boolean }) {
  const r = (run.result ?? {}) as CheckResult;
  const findings = [...(r.lint ?? []), ...(r.warnings ?? [])];
  return (
    <details open={open} className="stack">
      <summary className="row">
        <strong>Check #{run.id}</strong> <StatusBadge status={run.status} />
        <span className="muted small">
          {run.requested_by ? `testar agora por ${run.requested_by.github_login}` : "automático"} · {fmtTime(run.finished_at ?? run.created_at)}
        </span>
      </summary>
      <div className="stack" style={{ paddingTop: 8 }}>
        {r.error && <div className="alert bad">{r.error}</div>}
        {r.steps && (
          <table className="steps">
            <tbody>
              {r.steps.map((s) => (
                <tr key={s.name}>
                  <td>{s.name}</td>
                  <td><StatusBadge status={s.status} /></td>
                  <td className="num muted">{s.seconds ? `${s.seconds.toFixed(1)} s` : ""}</td>
                  <td>{s.detail && <pre style={{ whiteSpace: "pre-wrap" }}>{s.detail}</pre>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <Findings items={findings} />
        {r.generated_sql && <><h3>SQL do dry-run</h3><pre>{r.generated_sql}</pre></>}
        {r.schema_diff && <><h3>Diff do schema (antes → depois de aplicar)</h3><pre>{r.schema_diff}</pre></>}
      </div>
    </details>
  );
}

export { fmtTime };
