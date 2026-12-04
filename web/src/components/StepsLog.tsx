import { useState } from "react";
import type { CheckDatabase, CheckRun, CheckStep } from "../types";
import { resultOf, stepTone, TONE_MARK } from "./CheckRunView";

export type LogSection = { scope: string | null; name: string; header: string; body: string };

/**
 * O log do runner vem em blocos `### <etapa>: <comando e tempo>`. Com mais de um banco, o log de cada um começa com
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

const DB_LABEL: Record<CheckDatabase["status"], string> = {
  waiting: "aguardando", running: "rodando", succeeded: "passou", failed: "reprovou", error: "erro do hub",
};
const DB_TONE: Record<CheckDatabase["status"], string> = { waiting: "", running: "run", succeeded: "ok", failed: "bad", error: "bad" };

/**
 * Passos e log do check escolhido: um passo por linha (status, nome, tempo), que abre a saída do Liquibase dele
 * e o detalhe. Os passos que falharam e o lint com achado já vêm abertos. Com mais de um banco, uma aba por banco,
 * com o estado de cada um (aguardando, rodando, passou, reprovou).
 */
export function StepsLog({ run }: { run: CheckRun | null }) {
  const [tab, setTab] = useState<string | null>(null);
  if (!run) return <section className="panel" aria-label="Passos e log"><h2>Passos e log</h2><p className="muted">Nenhum check ainda.</p></section>;
  const r = resultOf(run);
  const steps = (r.steps ?? []).map((s) => { const x = stepScope(s); return { ...s, name: x.name, scope: x.scope ?? undefined }; });
  const sections = run.log ? splitLog(run.log) : [];
  const total = steps.reduce((acc, s) => acc + (s.seconds ?? 0), 0);
  // Os bancos: do resultado; em checks antigos, dos passos.
  const dbs: CheckDatabase[] = r.databases?.length ? r.databases
    : [...new Set(steps.map((s) => s.scope).filter((x): x is string => !!x))].map((scope) => ({
      scope, baseline: null, status: steps.some((s) => s.scope === scope && s.status === "failed") ? "failed" : "succeeded" }));
  const multi = dbs.length > 1;
  const current = multi ? (dbs.find((d) => d.scope === tab) ?? dbs.find((d) => d.status === "running")
    ?? dbs.find((d) => d.status === "failed" || d.status === "error") ?? dbs[0]) : null;
  const shown = current ? steps.filter((s) => s.scope === current.scope) : steps;
  const logOf = (name: string) => sections.filter((s) => (!current || s.scope === current.scope)
    && (s.name === name || s.name.startsWith(`${name} (`)));
  const running = dbs.find((d) => d.status === "running");

  return (
    <section className="panel" aria-label="Passos e log">
      <div className="row">
        <h2 style={{ margin: 0 }}>Passos e log</h2>
        <span className="muted small">check #{run.id}{!multi && r.baseline && <> · {r.baseline}</>}{total > 0 && <> · {total.toFixed(1)} s</>}</span>
      </div>
      {multi && (
        <p className="muted small" role="status" aria-label="Bancos do check" style={{ margin: "6px 0 0" }}>
          {running ? <>Rodando em <code>{running.scope}</code> · </> : null}
          {dbs.map((d) => `${d.scope}: ${DB_LABEL[d.status]}`).join(" · ")}
        </p>
      )}
      {r.error && <div className="alert bad">{r.error}</div>}
      {multi && (
        <div className="tabs scope-tabs" role="tablist" aria-label="Bancos">
          {dbs.map((d) => (
            <button key={d.scope} type="button" role="tab" aria-selected={d.scope === current!.scope} onClick={() => setTab(d.scope)}>
              <code>{d.scope}</code> <span className={`badge ${DB_TONE[d.status]}`}>{DB_LABEL[d.status]}</span>
            </button>
          ))}
        </div>
      )}
      {current?.baseline && <p className="muted small" style={{ margin: "8px 0 0" }}>Baseline {current.baseline}</p>}
      {!shown.length && !r.error && (
        <p className="muted">{run.status === "queued" ? "Na fila: o runner ainda não pegou este check."
          : current?.status === "waiting" ? `Aguardando: o runner roda os bancos um depois do outro.`
          : "Rodando: a tela atualiza sozinha."}</p>
      )}
      <div className="steps-log" role={multi ? "tabpanel" : undefined} aria-label={current ? `Passos em ${current.scope}` : undefined}>
        {shown.map((s) => {
          const tone = stepTone(s, run);
          const logs = logOf(s.name);
          const open = tone === "bad" || tone === "warn";
          return (
            <details key={`${s.scope}-${s.name}`} open={open}>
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
