/**
 * Uma numeração só nas telas: a versão da demanda (1.2, 1.2.1). O `version_number` das requisições é só a ordem
 * interna de aplicação e não aparece. Aqui ficam o nome da versão e o agrupamento das requisições por versão.
 */

/** O nome da versão: o rótulo (1.2), "aberta · DB-290" enquanto não fecha, ou "sem versão" (merge de antes delas). */
export function releaseName(label: string | null | undefined, jira?: string | null, releaseId?: number | null): string {
  if (label) return label;
  if (releaseId != null || jira) return jira ? `aberta · ${jira}` : "aberta";
  return "sem versão";
}

type Row = { request_id: number; version_number: number; release_id?: number | null; release_label?: string | null;
  jira_key?: string | null };

export type ReleaseGroup<T extends Row> = {
  key: string;
  releaseId: number | null;
  label: string | null;
  jira: string | null;
  items: T[];
  /** Ordem interna da primeira e da última requisição do grupo (o corte do deploy e do rollback). */
  first: number;
  last: number;
};

/** Junta linhas seguidas da mesma versão, mantendo a ordem de entrada. Sem versão: um grupo por requisição. */
export function groupByRelease<T extends Row>(rows: T[]): ReleaseGroup<T>[] {
  const out: ReleaseGroup<T>[] = [];
  for (const r of rows) {
    const key = r.release_id != null ? `r${r.release_id}` : `q${r.request_id}`;
    const g = out.at(-1);
    if (g && g.key === key) {
      g.items.push(r);
      g.first = Math.min(g.first, r.version_number); g.last = Math.max(g.last, r.version_number);
    } else {
      out.push({ key, releaseId: r.release_id ?? null, label: r.release_label ?? null, jira: r.jira_key ?? null,
        items: [r], first: r.version_number, last: r.version_number });
    }
  }
  return out;
}

/** "1.1, 1.2 e 1.2.1" */
export function listNames(names: string[]): string {
  const u = [...new Set(names)];
  return u.length < 2 ? u.join("") : `${u.slice(0, -1).join(", ")} e ${u.at(-1)}`;
}

export const groupName = <T extends Row>(g: ReleaseGroup<T>) => releaseName(g.label, g.jira, g.releaseId);
