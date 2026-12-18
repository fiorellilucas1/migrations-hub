import { SHARED } from "./scope";
import type { AppliedMigration, PendingVersion } from "./types";

/** As duas linhas de um banco (whitelabel e cliente) e o que precisa rodar para levá-lo a um par WL.X. */
export type LineKey = "whitelabel" | "client";
export type Pair = Record<LineKey, number>;
export type Row = { applied: boolean } & Partial<Omit<AppliedMigration, keyof PendingVersion>> & Partial<PendingVersion>
  & Pick<PendingVersion, "migration_id" | "version_number" | "request_id" | "title" | "scope">;
export type Version = Row & { number: number; line: LineKey };
export type Line = { key: LineKey; name: string; versions: Version[] };

/** As versões do banco em duas linhas, da mais nova para a mais antiga. Migration sem versão fica de fora. */
export function linesOf(rows: Row[], client: string): [Line, Line] {
  const of = (key: LineKey, name: string): Line => ({ key, name, versions: rows
    .filter((r) => r.number != null && (r.scope === SHARED) === (key === "whitelabel"))
    .map((r) => ({ ...r, number: r.number!, line: key })).sort((a, b) => b.number - a.number) });
  return [of("whitelabel", SHARED), of("client", client)];
}

/** O par em que o banco está: a maior aplicada de cada linha. */
export const pairOf = ([wl, own]: [Line, Line]): Pair => {
  const top = (l: Line) => l.versions.find((v) => v.applied)?.number ?? 0;
  return { whitelabel: top(wl), client: top(own) };
};

/** Até onde a linha do cliente pode ficar com a WL dada, sem passar de `upTo`. */
export const clientCap = (own: Line, upTo: number, wl: number): number =>
  own.versions.find((v) => v.number <= upTo && (v.min_whitelabel ?? 0) <= wl)?.number ?? 0;

const list = (vs: Version[]) => vs.map((v) => v.release_label).join(", ").replace(/, ([^,]*)$/, " e $1");

/**
 * O que roda para chegar ao par: desfaz o que passou dele, na ordem inversa da que entrou neste banco, e aplica o que
 * falta, na ordem de aprovação (o mesmo cálculo de POST /target-databases/{id}/move). `skipped`: o aviso de que uma
 * versão fica de fora com outra, aprovada depois dela, no banco.
 */
export function planOf(lines: [Line, Line], goal: Pair): { undo: Version[]; add: Version[]; skipped: string | null } {
  const all = lines.flatMap((l) => l.versions).sort((a, b) => a.version_number - b.version_number);
  const want = (v: Version) => v.number <= goal[v.line];
  const undo = all.filter((v) => v.applied && !want(v))
    .sort((a, b) => (b.applied_at ?? "").localeCompare(a.applied_at ?? "") || b.version_number - a.version_number);
  const add = all.filter((v) => !v.applied && want(v));
  const last = Math.max(0, ...all.filter(want).map((v) => v.version_number));
  const out = all.filter((v) => !want(v) && v.version_number < last);
  const after = out.length ? all.filter((v) => want(v) && v.version_number > out[0].version_number) : [];
  const many = (n: number, one: string, more: string) => (n > 1 ? more : one);
  return { undo, add, skipped: !out.length ? null
    : `${list(out)} ${many(out.length, "fica", "ficam")} fora, mas ${list(after)}, ${many(after.length, "aprovada", "aprovadas")} depois, ${many(after.length, "fica", "ficam")} no banco. Se mexerem no mesmo objeto, o schema pode divergir.` };
}
