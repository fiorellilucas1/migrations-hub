import type { ReactNode } from "react";
import type { CheckResult, CheckRun, LintFinding } from "../types";
import { StatusBadge, statusLabel } from "./StatusBadge";

const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("pt-BR") : "—");
const resultOf = (run: CheckRun) => (run.result ?? {}) as CheckResult;
// `lint` já traz todos os achados (erros e avisos); `warnings` é só o recorte dos avisos. Somar os dois repetia cada aviso.
export const findingsOf = (run?: CheckRun | null) => (run ? resultOf(run).lint ?? resultOf(run).warnings ?? [] : []);

export function Findings({ items }: { items: LintFinding[] }) {
  if (!items.length) return null;
  return (
    <div className="stack">
      {items.map((f, i) => (
        <div key={i} className={`alert ${f.level === "error" || f.rule === "irreversible" ? "bad" : "warn"}`}>
          <span className={`badge ${f.level === "error" || f.rule === "irreversible" ? "bad" : "warn"}`}>{f.rule}</span>{" "}
          {f.message} <code>{f.statement}</code>
        </div>
      ))}
    </div>
  );
}

const MARK: Record<string, string> = { passed: "✓", failed: "✗", skipped: "–" };
const who = (run: CheckRun) => (run.requested_by ? `rodado por ${run.requested_by.github_login}` : "automático");

/**
 * Coluna esquerda do detalhe: os passos do check escolhido e a lista dos outros checks,
 * que trocam o check mostrado ao clicar.
 */
export function CheckPanel({ runs, selected, onSelect, action }: {
  runs: CheckRun[];
  selected: CheckRun | null;
  onSelect: (run: CheckRun) => void;
  action?: ReactNode;
}) {
  if (!selected) return <section className="panel">{action}<h2>Checks</h2><p className="muted">Nenhum check ainda.</p></section>;
  const r = resultOf(selected);
  const findings = findingsOf(selected);
  const total = (r.steps ?? []).reduce((acc, s) => acc + (s.seconds ?? 0), 0);
  const others = runs.filter((c) => c.id !== selected.id);

  return (
    <section className="panel" aria-label="Check">
      {action}
      <div className="row">
        <h2 style={{ margin: 0 }}>Check #{selected.id}</h2>
        <StatusBadge status={selected.status} />
        {total > 0 && <span className="muted small mono" style={{ marginLeft: "auto" }}>{total.toFixed(1)} s</span>}
      </div>
      <span className="muted small">{who(selected)} · {fmtTime(selected.finished_at ?? selected.created_at)}</span>
      {r.baseline && <span className="muted small">baseline <code>{r.baseline}</code></span>}
      {r.error && <div className="alert bad">{r.error}</div>}
      {r.steps && (
        <ol className="steplist">
          {r.steps.map((s) => {
            const lintWarn = s.name === "lint" && s.status === "passed" && findings.length > 0;
            const cls = s.status === "failed" ? "bad" : lintWarn ? "warn" : "";
            return (
              <li key={s.name} className={cls} style={{ display: "block" }}>
                <div style={{ display: "flex", gap: 10 }}>
                  <span className={`mark ${s.status === "skipped" ? "skip" : ""}`} aria-hidden="true">{lintWarn ? "!" : MARK[s.status] ?? "·"}</span>
                  <span>{s.name}</span>
                  <span className="end">
                    {lintWarn ? `${findings.length} aviso(s)` : s.status !== "passed" ? statusLabel(s.status) : s.seconds ? `${s.seconds.toFixed(1)} s` : ""}
                  </span>
                </div>
                {s.detail && <pre className="step-detail">{s.detail}</pre>}
              </li>
            );
          })}
        </ol>
      )}
      {others.length > 0 && (
        <div className="stack" style={{ borderTop: "1px solid var(--line-soft)", paddingTop: 10 }}>
          <p className="eyebrow">Outros checks</p>
          <ul className="steplist">
            {others.map((c) => (
              <li key={c.id}>
                <button type="button" className="linklike" onClick={() => onSelect(c)} aria-label={`Ver check #${c.id}`}>
                  <span>#{c.id}</span><StatusBadge status={c.status} />
                  <span className="end small">{who(c)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export { fmtTime, resultOf };
