import type { CheckResult, CheckRun, CheckStep } from "../types";

/** Utilitários do check usados no detalhe da requisição (linha do tempo e passos e log). */
export const fmtTime = (s?: string | null) => (s ? new Date(s).toLocaleString("pt-BR") : "—");
export const fmtHour = (s?: string | null) =>
  (s ? new Date(s).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" }) : "—");
export const resultOf = (run: CheckRun) => (run.result ?? {}) as CheckResult;
// `lint` já traz todos os achados (erros e avisos); `warnings` é só o recorte dos avisos.
export const findingsOf = (run?: CheckRun | null) => (run ? resultOf(run).lint ?? resultOf(run).warnings ?? [] : []);
export const who = (run: CheckRun) => (run.requested_by ? `rodado por ${run.requested_by.github_login}` : "automático");

export type StepTone = "ok" | "warn" | "bad" | "na";

/** Cor de um passo: lint que passou com achado é aviso, como em toda a tela. */
export function stepTone(step: CheckStep, run: CheckRun): StepTone {
  if (step.status === "failed") return "bad";
  if (step.status === "skipped") return "na";
  return step.name === "lint" && findingsOf(run).length > 0 ? "warn" : "ok";
}

export const TONE_MARK: Record<StepTone, string> = { ok: "✓", warn: "!", bad: "✗", na: "–" };
