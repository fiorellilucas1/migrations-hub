import type { CheckResult, CheckRun, CheckStep } from "../types";

/** Utilitários do check usados no detalhe da requisição (linha do tempo e passos e log). */
export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("pt-BR") : "—");
export const fmtHour = (s?: string | null) =>
  (s ? new Date(s).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "—");
export const resultOf = (run: CheckRun) => (run.result ?? {}) as CheckResult;
// `lint` já traz todos os achados (erros e avisos); `warnings` é só o recorte dos avisos.
export const findingsOf = (run?: CheckRun | null) => (run ? resultOf(run).lint ?? resultOf(run).warnings ?? [] : []);
/** Quantos achados o lint deu: rodando, o `result` ainda não existe e a conta vem do andamento. */
export const lintCount = (run: CheckRun) =>
  (run.result ? findingsOf(run).length : run.progress?.find((s) => s.name === "lint")?.findings ?? 0);
export const isLive = (run?: CheckRun | null) => run?.status === "running" || run?.status === "queued";
export const who = (run: CheckRun) => (run.requested_by ? `rodado por ${run.requested_by.github_login}` : "automático");

export type StepTone = "ok" | "warn" | "bad" | "na";

/** Cor de um passo: lint que passou com achado é aviso, como em toda a tela. */
export function stepTone(step: Pick<CheckStep, "name" | "status">, run: CheckRun): StepTone {
  if (step.status === "failed") return "bad";
  if (step.status === "skipped") return "na";
  return step.name === "lint" && lintCount(run) > 0 ? "warn" : "ok";
}

export const TONE_MARK: Record<StepTone, string> = { ok: "✓", warn: "!", bad: "✗", na: "–" };

/** Os checks agrupados por rodada (um check por banco), da rodada mais recente para a mais antiga. */
export function batchesOf(runs: CheckRun[]): CheckRun[][] {
  const by = new Map<number, CheckRun[]>();
  for (const r of runs) by.set(r.batch, [...(by.get(r.batch) ?? []), r]);
  return [...by.values()].map((b) => b.sort((x, y) => x.id - y.id)).sort((a, b) => b[0].batch - a[0].batch);
}

/** O estado da rodada, como no hub: rodando enquanto algum banco roda; reprovada se algum reprovou. */
export function batchStatus(batch: CheckRun[]): CheckRun["status"] {
  const st = batch.map((r) => r.status);
  if (st.every((x) => x === "queued")) return "queued";
  if (st.some((x) => x === "queued" || x === "running")) return "running";
  if (st.includes("failed")) return "failed";
  if (st.includes("error")) return "error";
  return "succeeded";
}

/** O check a mostrar de uma rodada: o que reprovou, senão o que está rodando, senão o primeiro. */
export const pickRun = (batch: CheckRun[]) =>
  batch.find((r) => r.status === "failed" || r.status === "error") ?? batch.find((r) => r.status === "running") ?? batch[0];
