import type { CheckRun } from "../types";
import { findingsOf, resultOf } from "./CheckRunView";

export type LogSection = { name: string; header: string; body: string };

/** O log do runner vem em blocos que começam com `### <etapa>: <comando e tempo>`. */
export function splitLog(log: string): LogSection[] {
  return log.split(/^### /m).filter((part) => part.trim()).map((part) => {
    const nl = part.indexOf("\n");
    const header = (nl === -1 ? part : part.slice(0, nl)).trim();
    const body = nl === -1 ? "" : part.slice(nl + 1).replace(/\s+$/, "");
    const colon = header.indexOf(":");
    return { name: colon === -1 ? header : header.slice(0, colon), header: colon === -1 ? "" : header.slice(colon + 1).trim(), body };
  });
}

const MARK: Record<string, { mark: string; cls: string }> = {
  passed: { mark: "✓", cls: "ok" }, failed: { mark: "✗", cls: "bad" }, skipped: { mark: "–", cls: "na" },
};

/** Log do check escolhido, uma seção por etapa do runner (preparar, dry-run, lint com o Squawk, aplicar...). */
export function RunnerLog({ run }: { run: CheckRun | null }) {
  if (!run) return <p className="muted">Nenhum check ainda.</p>;
  if (!run.log) return <p className="muted">Sem log ainda: o check está na fila ou rodando.</p>;
  const steps = new Map((resultOf(run).steps ?? []).map((s) => [s.name, s.status]));
  const findings = findingsOf(run).length;
  return (
    <div className="stack runner-log">
      {splitLog(run.log).map((s, i) => {
        const status = steps.get(s.name);
        // Mesmo critério da coluna do check: lint que passou mas tem achado aparece como aviso.
        const m = s.name === "lint" && status === "passed" && findings > 0 ? { mark: "!", cls: "warn" } : status ? MARK[status] : undefined;
        const open = status === "failed" || (s.name === "lint" && !/nenhum achado/.test(s.body));
        return (
          <details key={i} open={open}>
            <summary>
              <span className={`cell-mark ${m?.cls ?? "na"}`} aria-hidden="true">{m?.mark ?? "·"}</span>
              <strong>{s.name}</strong> <span className="muted small mono">{s.header}</span>
            </summary>
            {s.body ? <pre>{s.body}</pre> : null}
          </details>
        );
      })}
    </div>
  );
}
