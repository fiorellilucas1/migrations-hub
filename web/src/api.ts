import type {
  GuidedOp, Overview, StatusOverview,
  HouseRule, HouseRuleIn, HouseRuleTestResult, HouseRuleExample, HouseRuleKind, HouseRuleTarget, LintLevel, LintRules, StandardsReview,
  ApiToken, ApiTokenCreated, AppliedMigration, DiscordLink, AuthConfig, CheckRun, Decision, DecisionCreate, Deployment, DeployProgress, DevUser, GitTree, Local, LocalAction, LocalContents, LocalEnv, LocalKey, LocalMirrors, LocalOption, Page, PendingVersion, Problem, Request, RequestCreate, RequestDetail, RequestPreview, JiraIssue, JiraIssueDetails, JiraStatus, RequestUpdate, ReviewQueueItem, ScopeAdmin, ScopeItem, ScopeSchema, TargetAdmin, TargetCreate, TargetDatabase, TargetUpdate, ReleaseList, User, UserAdmin, UserChange, Cargo, CargoCreate, CargoPatch, VersionMatrix, DriftCheck, DriftCheckSummary, DriftFix,
} from "./types";
import type {
  AlertCatalog, AlertDiscord, AlertPerson, AlertRule, AlertRuleIn, AlertTestResult, AlertTestTarget,
} from "./alerts/types";

export const API = "/api/v1";

/** Disparado em todo 401/403 (menos o do próprio /me): a sessão confere de novo se a pessoa ainda tem acesso. */
export const AUTH_CHECK_EVENT = "hub:auth-check";

/** Erro da API no formato problem+json, com a mensagem pronta para mostrar. */
export class ApiError extends Error {
  constructor(public status: number, public problem: Problem | null) {
    const fields = problem?.errors?.map((e) => (e.field ? `${e.field}: ${e.message}` : e.message)).join("; ");
    super([problem?.detail ?? problem?.title ?? `Erro ${status}`, fields].filter(Boolean).join(" — "));
  }
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(API + path, {
    credentials: "same-origin",
    ...init,
    headers: init.body ? { "content-type": "application/json", ...init.headers } : init.headers,
  });
  if (!res.ok) {
    let problem: Problem | null = null;
    try { problem = await res.json(); } catch { /* corpo vazio */ }
    if ((res.status === 401 || res.status === 403) && path !== "/me") window.dispatchEvent(new Event(AUTH_CHECK_EVENT));
    throw new ApiError(res.status, problem);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

const qs = (params: Record<string, string | number | boolean | undefined | null>) => {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "" && v !== false) p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
};

export const api = {
  me: () => call<User>("/me"),
  authConfig: () => call<AuthConfig>("/auth/config"),
  githubLoginUrl: `${API}/auth/github/login`,
  devUsers: () => call<{ items: DevUser[] }>("/auth/dev-users"),
  loginUrl: (githubId: number) => `${API}/auth/github/login?github_id=${githubId}`,
  logout: () => call<void>("/auth/logout", { method: "POST" }),
  impersonateUsers: () => call<{ items: DevUser[] }>("/auth/impersonate/users"),
  impersonate: (githubId: number) =>
    call<void>("/auth/impersonate", { method: "POST", body: JSON.stringify({ github_id: githubId }) }),
  stopImpersonating: () => call<void>("/auth/impersonate/stop", { method: "POST" }),

  listTargetAdmin: () => call<{ items: TargetAdmin[] }>("/admin/target-databases"),
  createTarget: (body: TargetCreate) =>
    call<TargetAdmin>("/admin/target-databases", { method: "POST", body: JSON.stringify(body) }),
  updateTarget: (id: number, body: TargetUpdate) =>
    call<TargetAdmin>(`/admin/target-databases/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  listScopeAdmin: () => call<{ items: ScopeAdmin[] }>("/admin/scopes"),
  createScope: (name: string, sql: string) =>
    call<ScopeAdmin>("/admin/scopes", { method: "POST", body: JSON.stringify({ name, sql }) }),
  listUsers: (f: { q?: string; page?: number; perPage?: number }) =>
    call<{ items: UserAdmin[]; total: number; page: number; per_page: number }>(
      `/users${qs({ q: f.q, page: f.page ?? 1, per_page: f.perPage ?? 8 })}`),
  patchUsers: (changes: UserChange[]) =>
    call<{ items: UserAdmin[] }>("/users", { method: "PATCH", body: JSON.stringify({ changes }) }),
  listCargos: () => call<{ items: Cargo[] }>("/cargos"),
  createCargo: (body: CargoCreate) => call<Cargo>("/cargos", { method: "POST", body: JSON.stringify(body) }),
  patchCargo: (key: string, body: CargoPatch) =>
    call<Cargo>(`/cargos/${encodeURIComponent(key)}`, { method: "PATCH", body: JSON.stringify(body) }),
  deleteCargo: (key: string) => call<void>(`/cargos/${encodeURIComponent(key)}`, { method: "DELETE" }),

  overview: () => call<Overview>("/overview"),
  status: () => call<StatusOverview>("/status"),
  requestCounts: (mine = false) => call<{ counts: Record<string, number> }>(`/requests/counts${mine ? "?mine=true" : ""}`),
  /** Os padrões do time conferidos no que está sendo pedido: o SQL ou as operações guiadas. */
  reviewStandards: (body: { sql: string } | { operations: GuidedOp[] }) =>
    call<StandardsReview>("/lint/review", { method: "POST", body: JSON.stringify(body) }),

  // Gestão > Linter (só gestor).
  listLintRules: () => call<LintRules>("/lint/rules"),
  patchLintLevels: (changes: { key: string; level: LintLevel }[]) =>
    call<LintRules>("/lint/rules", { method: "PATCH", body: JSON.stringify({ changes }) }),
  createHouseRule: (body: HouseRuleIn) => call<HouseRule>("/lint/house-rules", { method: "POST", body: JSON.stringify(body) }),
  updateHouseRule: (key: string, body: HouseRuleIn) =>
    call<HouseRule>(`/lint/house-rules/${encodeURIComponent(key)}`, { method: "PUT", body: JSON.stringify(body) }),
  deleteHouseRule: (key: string) => call<void>(`/lint/house-rules/${encodeURIComponent(key)}`, { method: "DELETE" }),
  exampleHouseRule: (target: HouseRuleTarget, kind: HouseRuleKind, params: Record<string, unknown>) =>
    call<HouseRuleExample>("/lint/example", { method: "POST", body: JSON.stringify({ target, kind, params }) }),
  testHouseRule: (rule: HouseRuleIn, sql: string) =>
    call<HouseRuleTestResult>("/lint/test", { method: "POST", body: JSON.stringify({ rule, sql }) }),

  // Gestão > Alertas (só gestor).
  alertCatalog: () => call<AlertCatalog>("/alerts/catalog"),
  listAlertRules: () => call<{ items: AlertRule[] }>("/alerts/rules"),
  getAlertRule: (id: number) => call<AlertRule>(`/alerts/rules/${id}`),
  createAlertRule: (body: AlertRuleIn) => call<AlertRule>("/alerts/rules", { method: "POST", body: JSON.stringify(body) }),
  updateAlertRule: (id: number, body: AlertRuleIn) =>
    call<AlertRule>(`/alerts/rules/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  setAlertRuleEnabled: (id: number, enabled: boolean) =>
    call<AlertRule>(`/alerts/rules/${id}`, { method: "PATCH", body: JSON.stringify({ enabled }) }),
  deleteAlertRule: (id: number) => call<void>(`/alerts/rules/${id}`, { method: "DELETE" }),
  alertDiscord: () => call<AlertDiscord>("/alerts/discord"),
  alertPeople: (q?: string, limit = 20) => call<{ items: AlertPerson[] }>(`/alerts/people${qs({ q, limit })}`),
  alertPeopleByIds: (ids: number[]) => call<{ items: AlertPerson[] }>(`/alerts/people${qs({ ids: ids.join(",") })}`),
  testAlert: (rule: AlertRuleIn, target: AlertTestTarget) =>
    call<AlertTestResult>("/alerts/test", { method: "POST", body: JSON.stringify({ rule, target }) }),

  listRequests: (f: { status?: string; mine?: boolean; q?: string; cursor?: string | null; limit?: number }) =>
    call<Page<Request>>(`/requests${qs({ ...f, limit: f.limit ?? 20 })}`),
  getRequest: (id: number) => call<RequestDetail>(`/requests/${id}`),
  previewRequest: (body: RequestCreate) =>
    call<RequestPreview>("/requests/preview", { method: "POST", body: JSON.stringify(body) }),
  createRequest: (body: RequestCreate) => call<RequestDetail>("/requests", { method: "POST", body: JSON.stringify(body) }),
  updateRequest: (id: number, body: RequestUpdate) =>
    call<RequestDetail>(`/requests/${id}`, { method: "PATCH", body: JSON.stringify(body) }),

  jiraStatus: () => call<JiraStatus>("/jira"),
  searchJira: (q: string, opts: { mine?: boolean; cursor?: string | null } = {}) =>
    call<{ items: JiraIssue[]; next: string | null }>(
      `/jira/issues${qs({ q, mine: opts.mine ? "true" : undefined, cursor: opts.cursor ?? undefined })}`),
  jiraIconUrl: (path: string) => `${API}/jira/icon?path=${encodeURIComponent(path)}`,
  jiraLinkUrl: `${API}/me/jira/link`,
  unlinkJira: () => call<void>("/me/jira", { method: "DELETE" }),
  jiraIssue: (key: string) => call<JiraIssue>(`/jira/issues/${encodeURIComponent(key)}`),
  jiraIssueDetails: (key: string) => call<JiraIssueDetails>(`/jira/issues/${encodeURIComponent(key)}/details`),
  jiraAvatarUrl: (url: string) => `${API}/jira/avatar?url=${encodeURIComponent(url)}`,

  reviewQueue: (cursor?: string | null) => call<Page<ReviewQueueItem>>(`/review-queue${qs({ cursor, limit: 50 })}`),
  decide: (migrationId: number, body: DecisionCreate) =>
    call<Decision>(`/migrations/${migrationId}/decisions`, { method: "POST", body: JSON.stringify(body) }),
  testNow: (migrationId: number) => call<CheckRun>(`/migrations/${migrationId}/check-runs`, { method: "POST" }),
  merge: (requestId: number) => call<RequestDetail>(`/requests/${requestId}/merge`, { method: "POST" }),

  versionMatrix: () => call<VersionMatrix>("/version-matrix"),
  gitTree: () => call<GitTree>("/git-tree"),
  listReleases: () => call<ReleaseList>("/releases"),
  myTokens: () => call<{ items: ApiToken[] }>("/me/tokens"),
  createToken: (name: string, expiresInDays: number | null) =>
    call<ApiTokenCreated>("/me/tokens", { method: "POST", body: JSON.stringify({ name, expires_in_days: expiresInDays }) }),
  revokeToken: (id: number) => call<void>(`/me/tokens/${id}`, { method: "DELETE" }),
  local: () => call<Local>("/local"),
  localOptions: () => call<{ items: LocalOption[] }>("/local/options"),
  createLocalKey: () => call<LocalKey>("/local/key", { method: "POST" }),
  deleteLocalKey: () => call<void>("/local/key", { method: "DELETE" }),
  createLocalEnv: (scope: string, mirrors: LocalMirrors) =>
    call<LocalEnv>("/local/envs", { method: "POST", body: JSON.stringify({ scope, mirrors }) }),
  actLocalEnv: (id: number, action: LocalAction) => call<LocalEnv>(`/local/envs/${id}/${action}`, { method: "POST" }),
  removeLocalEnv: (id: number) => call<LocalEnv>(`/local/envs/${id}`, { method: "DELETE" }),
  localEnvVersions: (id: number) => call<LocalContents>(`/local/envs/${id}/versions`),
  localPreview: (scope: string, mirrors: LocalMirrors) => call<LocalContents>(`/local/preview${qs({ scope, mirrors })}`),
  localEnvLog: (id: number) => call<{ log: string }>(`/local/envs/${id}/log`),
  myDiscord: () => call<DiscordLink>("/me/discord"),
  discordLinkUrl: `${API}/me/discord/link`,
  unlinkDiscord: () => call<void>("/me/discord", { method: "DELETE" }),
  listScopes: () => call<{ items: ScopeItem[] }>("/scopes"),
  scopeSchema: (scope: string) => call<ScopeSchema>(`/scopes/${encodeURIComponent(scope)}/schema`),
  listTargets: () => call<{ items: TargetDatabase[] }>("/target-databases"),
  appliedMigrations: (id: number) => call<{ items: AppliedMigration[] }>(`/target-databases/${id}/applied-migrations`),
  pendingVersions: (id: number, toVersion?: number | null) =>
    call<{ items: PendingVersion[] }>(`/target-databases/${id}/pending${qs({ to_version: toVersion })}`),
  moveTarget: (targetId: number, to: { whitelabel: number; client: number }, overrideReason?: string) =>
    call<{ items: Deployment[] }>(`/target-databases/${targetId}/move`, { method: "POST", body: JSON.stringify({
      ...to, ...(overrideReason ? { override_reason: overrideReason } : {}) }) }),
  revertRelease: (releaseId: number) =>
    call<RequestDetail>(`/releases/${releaseId}/revert`, { method: "POST" }),
  revertVersion: (versionNumber: number) =>
    call<RequestDetail>(`/versions/${versionNumber}/revert`, { method: "POST" }),
  getDrift: (targetId: number) =>
    call<{ latest: DriftCheck | null; history: DriftCheckSummary[]; fix: DriftFix | null;
      keep_request: { id: number; title: string; status: Request["status"] } | null }>(`/target-databases/${targetId}/drift`),
  keepDrift: (targetId: number, jiraIssue?: string) =>
    call<RequestDetail>(`/target-databases/${targetId}/drift/keep`, { method: "POST", body: JSON.stringify(jiraIssue ? { jira_issue: jiraIssue } : {}) }),
  listDriftFixes: () => call<{ items: DriftFix[] }>("/drift-fixes"),
  decideDriftFix: (fixId: number, decision: "approved" | "rejected", reason?: string) =>
    call<DriftFix>(`/drift-fixes/${fixId}/decision`, { method: "POST", body: JSON.stringify({ decision, reason: reason ?? null }) }),
  requestDrift: (targetId: number) => call<DriftCheck>(`/target-databases/${targetId}/drift`, { method: "POST" }),
  getDeployment: (id: number) => call<Deployment>(`/deployments/${id}`),
  deployProgress: (targetId: number) => call<{ progress: DeployProgress | null }>(`/target-databases/${targetId}/deploy-progress`),
  listDeployments: (targetId: number) => call<Page<Deployment>>(`/deployments${qs({ target_database_id: targetId, limit: 50 })}`),
};
