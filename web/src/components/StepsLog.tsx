import type { CheckRun, CheckStep } from "../types";
import { resultOf, stepTone, TONE_MARK } from "./CheckRunView";
import { StepBar } from "./RequestTimeline";

export type LogSection = { scope: string | null; name: string; header: string; body: string };

/**
 * O log do checker vem em blocos `### <etapa>: <comando e tempo>`. Com mais de um banco, o log de cada um começa com
 * `## banco <escopo> (baseline …)` e os blocos seguintes são dele.
 */
export function splitLog(log: string): LogSection[] {
  return log.split(/^(?=## banco )/m).flatMap((chunk) => {
    const m = /^## banco (\S+)[^\n]*\n?/.exec(chunk);
    const scope = m ? m[1] : null;
    const rest = m ? chunk.slice(m[0].length) : chunk;
    return rest.split(/^### /m).filter((part) => part.trim()).map((part) => {
      const nl = part.indexOf("\n");
      const header = (nl === -1 ? part : part.slice(0, nl)).trim();
      const body = nl === -1 ? "" : part.slice(nl + 1).replace(/\s+$/, "");
      const colon = header.indexOf(": ");
      return { scope, name: colon === -1 ? header.replace(/:$/, "") : header.slice(0, colon),
        header: colon === -1 ? "" : header.slice(colon + 2).trim(), body };
    });
  });
}

/** O banco de um passo. Checks antigos vinham com o banco no nome ("x:dev · aplicar"). */
export function stepScope(s: CheckStep): { scope: string | null; name: string } {
  if (s.scope) return { scope: s.scope, name: s.name };
  const i = s.name.indexOf(" · ");
  return i === -1 ? { scope: null, name: s.name } : { scope: s.name.slice(0, i), name: s.name.slice(i + 3) };
}

/**
 * Passos e log do check escolhido (um banco), recolhidos por padrão numa barra com o resumo (quantos passaram, o
 * tempo e a barrinha dos passos). Abrindo: um passo por linha (status, nome, tempo), que abre a saída do Liquibase
 * dele e o detalhe; os passos que falharam e o lint com achado já vêm abertos.
 */
export function StepsLog({ run }: { run: CheckRun | null }) {
  if (!run) return <section className="panel" aria-label="Passos e log"><h2>Passos e log</h2><p className="muted">Nenhum check ainda.</p></section>;
  const r = resultOf(run);
  const steps = (r.steps ?? []).map((s) => ({ ...s, name: stepScope(s).name }));
  const sections = run.log ? splitLog(run.log) : [];
  const total = steps.reduce((acc, s) => acc + (s.seconds ?? 0), 0);
  const logOf = (name: string) => sections.filter((s) => s.name === name || s.name.startsWith(`${name} (`));
  const tones = steps.map((s) => stepTone(s, run));
  const bad = tones.filter((t) => t === "bad").length;
  const warn = tones.filter((t) => t === "warn").length;
  const ran = tones.filter((t) => t !== "na").length;
  const summary = run.status === "queued" ? <span className="muted">na fila</span>
    : run.status === "running" ? <span className="muted">rodando…</span>
    : r.error && !steps.length ? <span className="bad-text">erro no check</span>
    : bad ? <span className="bad-text">{bad === 1 ? "1 passo falhou" : `${bad} passos falharam`}</span>
    : <span className="ok-text">{ran} de {steps.length} passaram{warn ? <span className="warn-text"> · lint com achado</span> : null}</span>;

  return (
    <section aria-label="Passos e log">
    <details className="panel steps-panel">
      <summary>
        <span className="steps-chevron" aria-hidden="true">›</span>
        <strong>Passos e log</strong>
        {summary}
        <span className="muted small mono">check #{run.id}{run.scope && <> · <code>{run.scope}</code></>}{total > 0 && <> · {total.toFixed(1)} s</>}</span>
        <StepBar runs={[run]} mini />
      </summary>
      <span className="muted small">{r.baseline && <>baseline {r.baseline}</>}</span>
      {r.error && <div className="alert bad">{r.error}</div>}
      {!steps.length && !r.error && (
        <p className="muted">{run.status === "queued" ? "Na fila: o checker ainda não pegou este check."
          : "Rodando: a tela atualiza sozinha."}</p>
      )}
      <div className="steps-log">
        {steps.map((s, idx) => {
          const tone = tones[idx];
          const logs = logOf(s.name);
          const open = tone === "bad" || tone === "warn";
          return (
            <details key={idx} open={open}>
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
    </details>
    </section>
  );
}
