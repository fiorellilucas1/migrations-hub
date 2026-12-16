import { groupByRelease, type ReleaseGroup } from "./release";
import { covers } from "./scope";
import type { MatrixState, MatrixTarget, VersionMatrix } from "./types";

/** Onde cada versão já chegou, a partir da matriz da API (estado de cada requisição em cada banco). */
export type VersionGroup = ReleaseGroup<VersionMatrix["versions"][number] & { i: number }>;
export type Bank = { target: MatrixTarget; state: MatrixState; reason: string | null };

export const ENVS = ["dev", "stg", "prod"] as const;
export const STATE: Record<MatrixState, { label: string; cls: string }> = {
  applied: { label: "aplicada", cls: "ok" },
  pending: { label: "pendente", cls: "warn" },
  blocked: { label: "espera a ordem", cls: "" },
  running: { label: "rodando", cls: "run" },
  failed: { label: "falhou", cls: "bad" },
  not_applicable: { label: "não se aplica", cls: "" },
};

// Estado de uma versão num banco, a partir das requisições dela: o que mais pede atenção ganha.
const WORST: MatrixState[] = ["running", "failed", "blocked", "pending", "applied", "not_applicable"];

/** Uma entrada por versão, da mais nova para a mais antiga. */
export const versionGroups = (m: VersionMatrix): VersionGroup[] => groupByRelease(m.versions.map((v, i) => ({ ...v, i })));

/** Os bancos para onde a versão vai, com o estado dela em cada um. */
export function banksOf(g: VersionGroup, targets: MatrixTarget[]): Bank[] {
  return targets.filter((t) => covers(g.items[0].scope, t.client)).map((target) => {
    const cells = g.items.map((v) => target.cells[v.i]);
    const state = WORST.find((s) => cells.some((c) => c.state === s)) ?? "not_applicable";
    return { target, state, reason: cells.find((c) => c.state === state && c.reason)?.reason ?? null };
  });
}

/** Os ambientes que existem nesses bancos, na ordem da promoção. */
export const envsOf = (targets: { environment: string }[]) => ENVS.filter((e) => targets.some((t) => t.environment === e));

/** O ambiente escolhido, se ele existir; senão o último da promoção (prod, quando há). */
export const pickEnv = (wanted: string | null, envs: readonly string[]) =>
  (wanted && envs.includes(wanted) ? wanted : envs.at(-1)) ?? "";

/** Link para o deploy de uma versão num banco: abre com ela escolhida como alvo. */
export const deployLink = (targetId: number, label: string | null) =>
  `/databases/${targetId}${label ? `?to=${encodeURIComponent(label)}` : ""}`;
