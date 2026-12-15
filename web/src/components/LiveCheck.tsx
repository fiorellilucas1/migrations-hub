import type { CheckRun } from "../types";
import { Icon } from "./Icon";

/** Os passos do runner, na ordem em que rodam (app/runner/run.py). */
export const STEPS = ["preparar", "dry-run", "lint", "aplicar", "desfazer", "reaplicar"];

/** O check rodando, passo a passo. Some quando termina: aí quem conta é o resumo de "Passos e log". */
export function LiveCheck({ run }: { run: CheckRun | null }) {
  if (!run || (run.status !== "running" && run.status !== "queued")) return null;
  const done = run.progress ?? [];
  const running = run.status === "running";
  return (
    <section className="panel live-check" aria-label="Check ao vivo">
      <div className="row spread">
        <strong>{running ? "Check rodando" : "Check na fila"}</strong>
        <span className="muted small" role="status">{running ? `${done.length} de ${STEPS.length} passos` : "o runner já vai pegar"}</span>
      </div>
      <div className="track"><div style={{ transform: `scaleX(${done.length / STEPS.length})` }} /></div>
      <ol>
        {STEPS.map((name, i) => {
          const s = done.find((x) => x.name === name);
          const now = running && !s && i === done.length;
          return (
            <li key={name} className={s ? s.status : now ? "now" : ""}>
              {s?.status === "passed" ? <Icon name="check" size={16} className="drawn" /> : s?.status === "failed" ? <Icon name="cross" size={16} className="drawn" />
                : now ? <span className="spinner" aria-hidden="true" /> : <span className="todo" aria-hidden="true" />}
              <span>{name}</span>
              <span className="muted small">{s ? (s.status === "skipped" ? "pulado" : `${s.seconds.toFixed(1)} s`) : ""}</span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}
