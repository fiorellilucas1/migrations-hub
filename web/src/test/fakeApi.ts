import { vi } from "vitest";
import type {
  AppliedMigration, CheckRun, Deployment, DeployProgress, DriftCheck, DriftFix, PendingVersion, Request, RequestDetail, TargetDatabase, User,
} from "../types";

/** Simula a API trocando o `fetch`: cada rota responde o que o teste mandar. Guarda as chamadas. */
export type Route = { method?: string; path: string | RegExp; status?: number; body?: unknown };
export type Call = { method: string; path: string; body: unknown };

export function fakeApi(routes: Route[]) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/v1", "") + url.search;
    const method = init?.method ?? "GET";
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const route = routes.find((r) => (r.method ?? "GET") === method &&
      (typeof r.path === "string" ? r.path === path || r.path === url.pathname.replace("/api/v1", "") : r.path.test(path)));
    if (!route) return new Response(JSON.stringify({ title: "Não encontrado", status: 404 }), { status: 404 });
    const status = route.status ?? 200;
    return new Response(status === 204 ? null : JSON.stringify(route.body ?? {}), { status });
  });
  return calls;
}

const NO_WRITE = { can_create: false, can_self_approve: false, can_merge: false, can_deploy_dev: false, can_deploy_stg: false, can_deploy_prod: false };
export const ANA: User = { id: 1, github_id: 1001, github_login: "dev-ana", name: "Ana", role: "dev", can_approve: false, is_active: true, can_impersonate: false, impersonated_by: null, can_manage_users: false, ...NO_WRITE, can_create: true };
export const BIA: User = { id: 2, github_id: 1002, github_login: "dba-bia", name: "Bia", role: "dba", can_approve: true, is_active: true, can_impersonate: false, impersonated_by: null, can_manage_users: false,
  can_create: true, can_self_approve: false, can_merge: true, can_deploy_dev: true, can_deploy_stg: true, can_deploy_prod: true };
/** Um leitor: só vê. */
export const VIEWER: User = { ...ANA, id: 3, github_id: 1003, github_login: "leitor-leo", name: "Léo", role: "viewer", ...NO_WRITE };
export const DEV_USERS = { items: [ANA, BIA].map(({ github_id, github_login, name, role, can_approve }) => ({ github_id, github_login, name, role, can_approve })) };

export const NOW = "2026-11-28T12:00:00Z";

export const request = (over: Partial<Request> = {}): Request => ({
  id: 7, requester: { id: 1, github_login: "dev-ana", name: "Ana" }, title: "Adicionar email em member",
  mode: "guided", scope: "whitelabel",
  input: { operations: [{ type: "add_column", table: "iam.member", column: { name: "email", data_type: "varchar(255)", nullable: true, primary_key: false } }] },
  status: "awaiting_dba", retesting: false, generation_error: null, branch: "migration/7-adicionar-email-em-member", publish_error: null,
  created_via: "web", jira: null,
  created_at: NOW, updated_at: NOW, ...over,
});

export const checkRun = (over: Partial<CheckRun> = {}): CheckRun => ({
  id: 3, migration_id: 5, scope: "clientea", batch: over.id ?? 3, status: "succeeded", requested_by: null, created_at: NOW, finished_at: NOW, log: null, progress: null,
  result: {
    steps: [
      { name: "preparar", status: "passed", seconds: 1.2, detail: null },
      { name: "desfazer", status: "passed", seconds: 0.7, detail: null },
    ],
    generated_sql: "ALTER TABLE iam.member ADD email VARCHAR(255);", warnings: [], lint: [], schema_diff: "+ email",
  } as unknown as CheckRun["result"],
  ...over,
});

export const detail = (over: Partial<RequestDetail> = {}): RequestDetail => ({
  ...request(),
  generated_file: { file_path: "changelogs/whitelabel-dev/r7_adicionar-email-em-member.yaml", content: "databaseChangeLog: []" },
  migrations: [{
    id: 5, request_id: 7, changeset_id: "r7-adicionar-email-em-member", file_path: "changelogs/whitelabel-dev/r7.yaml",
    scope: "whitelabel", commit_sha: "a".repeat(40), is_latest_commit: true, version_number: null,
    release_id: null, release_label: null, release_closed_at: null,
    generated_sql: "ALTER TABLE iam.member ADD email VARCHAR(255);", warnings: [], latest_check_status: "succeeded", check_outdated: false,
    created_at: NOW, check_runs: [checkRun()], decisions: [],
  }],
  ...over,
});

// --- versões, bancos e deploys (Front 2) ---

export const TARGETS: TargetDatabase[] = [
  { id: 1, client: "clientea", environment: "dev", wave: 1, is_active: true, current_version: 2, current_release: "1.2", pending_count: 1, drift_status: "done", drift_color: "yellow" },
  { id: 2, client: "clientea", environment: "prod", wave: 2, is_active: true, current_version: null, current_release: null, pending_count: 3, drift_status: null, drift_color: null },
];

export const applied = (n: number, over: Partial<AppliedMigration> = {}): AppliedMigration => ({
  migration_id: 100 + n, version_number: n, scope: "whitelabel", applied_at: NOW, request_id: 10 + n, title: `Versão ${n}`,
  reverted_by: null, revert_request_id: null, ...rel(n), reverted_by_release: null, release_revert_request_id: null, ...over,
});

/** Por padrão, cada requisição n é a versão 1.n da demanda DB-10n. */
const rel = (n: number) => ({ release_id: n, release_label: `1.${n}`, jira_key: `DB-10${n}` });

export const pending = (n: number, sql = `CREATE TABLE iam.v${n} (id int);`, blocked_reason: string | null = null,
  over: Partial<PendingVersion> = {}): PendingVersion => ({
  version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope: "whitelabel",
  file_path: `changelogs/whitelabel-dev/r${10 + n}_v.yaml`, changeset_id: `r${10 + n}-v`, generated_sql: sql, blocked_reason,
  ...rel(n), ...over,
});

export const deployment = (over: Partial<Deployment> = {}): Deployment => ({
  id: 50, migration_id: 101, version_number: 1, release_label: "1.1", target_database_id: 1, kind: "apply", status: "succeeded",
  executed_by: { id: 2, github_login: "dba-bia", name: "Bia" }, liquibase_deployment_id: "1234567890",
  log: "### liquibase update ...\nUPDATE SUMMARY", created_at: NOW, started_at: NOW, finished_at: NOW, ...over,
});

/** Um deploy grande no meio: 1.3 inteira e parte da 1.4. */
export const progress = (over: Partial<DeployProgress> = {}): DeployProgress => ({
  kind: "apply", status: "running", total: 83, done: 34,
  releases: [{ release_id: 3, release_label: "1.3", total: 31, done: 31 }, { release_id: 4, release_label: "1.4", total: 52, done: 3 }],
  current: { deployment_id: 84, request_id: 446, title: "Cria cupons", release_id: 4, release_label: "1.4" }, ...over,
});

// --- schema do escopo (modo guiado) ---

const scol = (name: string, type: string, over: object = {}) =>
  ({ name, type, nullable: true, default: null, primary_key: false, identity: false, ...over });
/** Um schema pequeno para o modo guiado: iam.member (id, name). */
export const SCHEMA_MIN = {
  scope: "whitelabel", main_version: 1, baseline: "baselines/local-dev.sql@abc", taken_at: NOW,
  schemas: [{ name: "iam", sequences: [], tables: [{ name: "member", columns: [
    scol("id", "bigint", { nullable: false, primary_key: true }), scol("name", "text", { nullable: false })],
    indexes: [{ name: "pk_member", columns: ["id"], unique: true, primary: true }], foreign_keys: [] }] }],
};
export const SCHEMA_ROUTE = { path: "/scopes/whitelabel/schema", body: SCHEMA_MIN };

export const driftCheck = (over: Partial<DriftCheck> = {}): DriftCheck => ({
  id: 9, target_database_id: 1, status: "done", color: "yellow", expected_versions: [1, 2], expected_releases: ["1.1", "1.2"],
  items: [{
    object_key: "iam.member", object_type: "TABLE", kind: "changed",
    photo_ddl: "CREATE TABLE iam.member (id bigint, phone text);", expected_ddl: "CREATE TABLE iam.member (id bigint);",
    revert_sql: "ALTER TABLE iam.member DROP COLUMN phone;", renamed: [], cascade: [],
  }],
  script_sql: "-- changed: table iam.member\nALTER TABLE iam.member DROP COLUMN phone;", reasons: [], log: "1 diferença(s)",
  created_at: NOW, started_at: NOW, finished_at: NOW, requested_by: null, ...over,
});

export const driftFix = (over: Partial<DriftFix> = {}): DriftFix => ({
  id: 4, target_database_id: 1, client: "clientea", environment: "dev", drift_check_id: 9,
  script_sql: "ALTER TABLE iam.member DROP COLUMN phone;", lint: [], status: "awaiting_dba", reason: null, log: null,
  created_at: NOW, decided_at: null, started_at: null, finished_at: null, decided_by: null, ...over,
});
