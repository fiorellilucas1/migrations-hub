/**
 * Escopo da requisição: `whitelabel` (vale para todos os clientes) ou o nome do cliente. O ambiente não é escopo: a
 * versão vai de dev para prod pelo deploy.
 */
export const SCOPE_RE = /^[a-z0-9_-]+$/;
export const SHARED = "whitelabel";

/** A versão do escopo vale para os bancos do cliente? */
export const covers = (scope: string, client: string) => scope === SHARED || scope === client;

export type ScopeKind = "all" | "client";
export const scopeKind = (scope: string): ScopeKind => (scope === SHARED ? "all" : "client");

/** Para quem o escopo vale, em palavras. */
export const describeScope = (scope: string) => (scope === SHARED ? "todos os clientes" : `o cliente ${scope}`);

export const SCOPE_GROUPS: { kind: ScopeKind; label: string }[] = [
  { kind: "all", label: "Whitelabel" }, { kind: "client", label: "Clientes" },
];
