/**
 * Escopo da requisição: `whitelabel` (todos os bancos), `whitelabel:<ambiente>` (todos os bancos do ambiente),
 * `<cliente>` (o cliente em todos os ambientes) ou `<cliente>:<ambiente>` (um banco). O whitelabel também é um
 * cliente, com bancos próprios, que entram em todo escopo whitelabel.
 */
export const SCOPE_RE = /^[a-z0-9_-]+(:(dev|stg|prod))?$/;
const SHARED = "whitelabel";

export function scopeParts(scope: string): { client: string; env: string | null } {
  const [client, env] = scope.split(":");
  return { client, env: env ?? null };
}

/** O escopo vale para o banco (cliente, ambiente)? */
export function covers(scope: string, client: string, env: string): boolean {
  const p = scopeParts(scope);
  return (p.client === SHARED || p.client === client) && (p.env === null || p.env === env);
}

export type ScopeKind = "all" | "env" | "client" | "db";
export function scopeKind(scope: string): ScopeKind {
  const p = scopeParts(scope);
  if (p.client === SHARED) return p.env ? "env" : "all";
  return p.env ? "db" : "client";
}

/** Para quem o escopo vale, em palavras. */
export function describeScope(scope: string): string {
  const p = scopeParts(scope);
  switch (scopeKind(scope)) {
    case "all": return "todos os bancos";
    case "env": return `todos os bancos de ${p.env}`;
    case "client": return `${p.client} em todos os ambientes`;
    default: return "um banco";
  }
}

export const SCOPE_GROUPS: { kind: ScopeKind; label: string }[] = [
  { kind: "all", label: "Todos" }, { kind: "env", label: "Por ambiente" },
  { kind: "client", label: "Por cliente" }, { kind: "db", label: "Um banco" },
];
