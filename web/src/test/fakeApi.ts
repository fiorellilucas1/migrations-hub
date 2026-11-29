import { vi } from "vitest";
import type {
  AppliedMigration, CheckRun, Deployment, PendingVersion, Request, RequestDetail, TargetDatabase, User, Version,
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

export const ANA: User = { id: 1, github_id: 1001, github_login: "dev-ana", name: "Ana", role: "dev", can_approve: false, is_active: true };
export const BIA: User = { id: 2, github_id: 1002, github_login: "dba-bia", name: "Bia", role: "dba", can_approve: true, is_active: true };
export const DEV_USERS = { items: [ANA, BIA].map(({ github_id, github_login, name, role, can_approve }) => ({ github_id, github_login, name, role, can_approve })) };

const NOW = "2026-11-28T12:00:00Z";

export const request = (over: Partial<Request> = {}): Request => ({
  id: 7, requester: { id: 1, github_login: "dev-ana", name: "Ana" }, title: "Adicionar email em member",
  mode: "guided", scope: "core",
  input: { operations: [{ type: "add_column", table: "iam.member", column: { name: "email", data_type: "varchar(255)", nullable: true, primary_key: false } }] },
  status: "awaiting_dba", generation_error: null, branch: "migration/7-adicionar-email-em-member", publish_error: null,
  created_at: NOW, updated_at: NOW, ...over,
});

export const checkRun = (over: Partial<CheckRun> = {}): CheckRun => ({
  id: 3, migration_id: 5, status: "succeeded", requested_by: null, created_at: NOW, finished_at: NOW, log: null,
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
  generated_file: { file_path: "changelogs/core/r7_adicionar-email-em-member.yaml", content: "databaseChangeLog: []" },
  migrations: [{
    id: 5, request_id: 7, changeset_id: "r7-adicionar-email-em-member", file_path: "changelogs/core/r7.yaml",
    scope: "core", commit_sha: "a".repeat(40), is_latest_commit: true, version_number: null,
    generated_sql: "ALTER TABLE iam.member ADD email VARCHAR(255);", warnings: [], latest_check_status: "succeeded", check_outdated: false,
    created_at: NOW, check_runs: [checkRun()], decisions: [],
  }],
  ...over,
});

// --- versões, bancos e deploys (Front 2) ---

export const version = (n: number, over: Partial<Version> = {}): Version => ({
  version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope: "core",
  merged_at: NOW, merge_commit_sha: "b".repeat(40), ...over,
});

export const TARGETS: TargetDatabase[] = [
  { id: 1, client: "clientea", environment: "dev", wave: 1, is_active: true, current_version: 2, pending_count: 1 },
  { id: 2, client: "clientea", environment: "prod", wave: 2, is_active: true, current_version: null, pending_count: 3 },
];

export const applied = (n: number, over: Partial<AppliedMigration> = {}): AppliedMigration => ({
  migration_id: 100 + n, version_number: n, scope: "core", applied_at: NOW, request_id: 10 + n, title: `Versão ${n}`,
  reverted_by: null, revert_request_id: null, ...over,
});

export const pending = (n: number, sql = `CREATE TABLE iam.v${n} (id int);`): PendingVersion => ({
  version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope: "core",
  file_path: `changelogs/core/r${10 + n}_v.yaml`, changeset_id: `r${10 + n}-v`, generated_sql: sql,
});

export const deployment = (over: Partial<Deployment> = {}): Deployment => ({
  id: 50, migration_id: 101, version_number: 1, target_database_id: 1, kind: "apply", status: "succeeded",
  executed_by: { id: 2, github_login: "dba-bia", name: "Bia" }, liquibase_deployment_id: "1234567890",
  log: "### liquibase update ...\nUPDATE SUMMARY", created_at: NOW, started_at: NOW, finished_at: NOW, ...over,
});
