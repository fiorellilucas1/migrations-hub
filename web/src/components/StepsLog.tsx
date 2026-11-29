import type { CheckRun } from "../types";
import { resultOf, stepTone, TONE_MARK } from "./CheckRunView";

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

/**
 * Passos e log do check escolhido: um passo por linha (status, nome, tempo), que abre a saída do Liquibase dele
 * e o detalhe. Os passos que falharam e o lint com achado já vêm abertos.
 */
export function StepsLog({ run }: { run: CheckRun | null }) {
  if (!run) return <section className="panel" aria-label="Passos e log"><h2>Passos e log</h2><p className="muted">Nenhum check ainda.</p></section>;
  const r = resultOf(run);
  const steps = r.steps ?? [];
  const sections = run.log ? splitLog(run.log) : [];
  const total = steps.reduce((acc, s) => acc + (s.seconds ?? 0), 0);
  const logOf = (name: string) => sections.filter((s) => s.name === name || s.name.startsWith(`${name} (`));

  return (
    <section className="panel" aria-label="Passos e log">
      <div className="row">
        <h2 style={{ margin: 0 }}>Passos e log</h2>
        <span className="muted small">check #{run.id}{r.baseline && <> · {r.baseline}</>}{total > 0 && <> · {total.toFixed(1)} s</>}</span>
      </div>
      {r.error && <div className="alert bad">{r.error}</div>}
      {!steps.length && !r.error && (
        <p className="muted">{run.status === "queued" ? "Na fila: o runner ainda não pegou este check." : "Rodando: a tela atualiza sozinha."}</p>
      )}
      <div className="steps-log">
        {steps.map((s) => {
          const tone = stepTone(s, run);
          const logs = logOf(s.name);
          const open = tone === "bad" || tone === "warn";
          return (
            <details key={s.name} open={open}>
              <summary>
                <span className={`cell-mark ${tone}`} aria-hidden="true">{TONE_MARK[tone]}</span>
                <strong>{s.name}</strong>
                <span className="muted small mono">{logs[0]?.header.replace(/\(exit.*$/, "").trim()}</span>
                <span className="step-time muted small">{s.status === "skipped" ? "pulado" : s.seconds ? `${s.seconds.toFixed(1)} s` : ""}</span>
              </summary>
              {s.detail && <pre className="step-detail-box">{s.detail}</pre>}
              {logs.map((l, i) => l.body && <pre key={i}>{logs.length > 1 ? `### ${l.name}: ${l.header}\n` : ""}{l.body}</pre>)}
              {!s.detail && !logs.some((l) => l.body) && <p className="muted small">Sem saída registrada.</p>}
            </details>
          );
        })}
      </div>
    </section>
  );
}
