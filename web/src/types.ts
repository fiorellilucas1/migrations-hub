import type { components, paths } from "./api-types";

type S = components["schemas"];

export type User = S["User"];
export type Release = S["Release"];
export type ReleasePending = S["ReleasePending"];
/** `upcoming`: demandas com requisição em andamento e nenhuma versão aberta ainda. */
export type ReleaseList = { items: Release[];
  upcoming: { jira_key: string; jira_summary: string | null; scope: string; pending: ReleasePending[] }[] };
export type UserAdmin = S["UserAdmin"];
export type TargetAdmin = S["TargetAdmin"];
export type Baseline = S["Baseline"];
export type ScopeAdmin = S["ScopeAdmin"];
export type TargetCreate = S["TargetCreate"];
export type TargetUpdate = S["TargetUpdate"];
export type UserChange = S["UserChange"];
export type Cargo = S["Cargo"];
export type CargoCreate = S["CargoCreate"];
export type CargoPatch = S["CargoPatch"];
export type AuthConfig = paths["/auth/config"]["get"]["responses"]["200"]["content"]["application/json"];
export type UserSummary = S["UserSummary"];
export type Request = S["Request"];
export type RequestStatus = S["RequestStatus"];
export type RequestCreate = S["RequestCreate"];
export type RequestUpdate = S["RequestUpdate"];
export type RequestDetail = S["RequestDetail"];
export type RequestJira = S["RequestJira"];
export type JiraIssue = S["JiraIssue"];
export type JiraIssueDetails = S["JiraIssueDetails"];
export type JiraPerson = S["JiraPerson"];
export type JiraAdf = S["JiraAdf"];
export type JiraStatus = paths["/jira"]["get"]["responses"]["200"]["content"]["application/json"];
export type MigrationWithRuns = RequestDetail["migrations"][number];
export type Migration = S["Migration"];
export type CheckRun = S["CheckRun"];
export type Decision = S["Decision"];
export type DecisionCreate = S["DecisionCreate"];
export type LintFinding = S["LintFinding"];
export type ReviewQueueItem = S["ReviewQueueItem"];
export type ColumnDef = S["ColumnDef"];
export type CreateTableOp = S["CreateTableOp"];
export type AddColumnOp = S["AddColumnOp"];
export type GuidedInput = S["GuidedInput"];
export type GuidedOp = GuidedInput["operations"][number];
export type RequestPreview = S["RequestPreview"];
export type SqlInput = S["SqlInput"];
export type Problem = S["Problem"];
export type Version = S["Version"];
export type TargetDatabase = S["TargetDatabase"];
export type AppliedMigration = S["AppliedMigration"];
export type PendingVersion = S["PendingVersion"];
export type Deployment = S["Deployment"];
export type DriftCheck = S["DriftCheck"];
export type DriftCheckSummary = S["DriftCheckSummary"];
export type DriftItem = S["DriftItem"];
export type DriftColor = S["DriftColor"];
export type DriftFix = S["DriftFix"];
export type DriftFixStatus = S["DriftFixStatus"];
export type VersionMatrix = S["VersionMatrix"];
export type MatrixTarget = VersionMatrix["targets"][number];
export type MatrixState = MatrixTarget["cells"][number]["state"];
export type GitTree = S["GitTree"];
export type ScopeSchema = S["ScopeSchema"];
export type ApiToken = S["ApiToken"];
export type ApiTokenCreated = S["ApiTokenCreated"];
export type DiscordLink = S["DiscordLink"];
export type ScopeItem = S["ScopeList"]["items"][number];
export type GitBranch = GitTree["branches"][number];
export type GitCommit = GitBranch["commits"][number];

export type DevUser = { github_id: number; github_login: string; name?: string | null; role: S["Role"]; can_approve: boolean };

/** `CheckRun.result` vem como objeto livre no contrato; este é o formato que o runner grava. */
export type CheckStep = { name: string; status: "passed" | "failed" | "skipped"; seconds: number; detail: string | null;
  scope?: string };
export type CheckResult = {
  steps?: CheckStep[];
  generated_sql?: string | null;
  lint?: LintFinding[];
  warnings?: LintFinding[];
  schema_diff?: string | null;
  error?: string | null;
  baseline?: string | null;
  rollback_sql?: string | null;
};

export type Page<T> = { items: T[]; next_cursor?: string | null };
