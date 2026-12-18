/**
 * A versão é uma por requisição aprovada, numerada na linha do escopo: WL 43, flamengo 8. A de um banco é o par WL.X
 * (42.5). O `version_number` é só a ordem interna de aplicação e não aparece.
 */

/** O nome da versão (WL 43), ou "sem versão". */
export const releaseName = (label: string | null | undefined): string => label ?? "sem versão";

type Row = { request_id: number; version_number: number; release_id?: number | null; release_label?: string | null };

export type ReleaseGroup<T extends Row> = {
  key: string;
  releaseId: number | null;
  label: string | null;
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
      out.push({ key, releaseId: r.release_id ?? null, label: r.release_label ?? null,
        items: [r], first: r.version_number, last: r.version_number });
    }
  }
  return out;
}

/** "WL 42, flamengo 7 e WL 43" */
export function listNames(names: string[]): string {
  const u = [...new Set(names)];
  return u.length < 2 ? u.join("") : `${u.slice(0, -1).join(", ")} e ${u.at(-1)}`;
}

export const groupName = <T extends Row>(g: ReleaseGroup<T>) => releaseName(g.label);
