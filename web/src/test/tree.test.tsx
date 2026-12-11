import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, DEV_USERS, fakeApi, TARGETS } from "./fakeApi";
import { renderAt } from "./render";
import type { GitBranch, GitCommit, GitTree } from "../types";

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }, { path: /^\/releases/, body: { items: [] } }];
const commit = (id: number, over: Partial<GitCommit> = {}): GitCommit => ({
  migration_id: id, commit_sha: String(id).padStart(2, "0").repeat(20), created_at: "2026-11-29T18:30:00Z",
  check_status: "succeeded", lint_findings: 0, ...over,
});
const branch = (id: number, over: Partial<GitBranch> = {}): GitBranch => ({
  request_id: id, title: `Requisição ${id}`, status: "merged", scope: "whitelabel", branch: `migration/${id}-x`,
  requester_login: "dev-ana", reverts_version: null, reverted_by_version: null, approved_by: "dba-bia",
  version_number: null, merge_commit_sha: null, merged_at: null, file_path: `changelogs/whitelabel-dev/r${id}_x.yaml`,
  commits: [commit(id * 10)], applied_on: [], ...over,
});
const merged = (id: number, v: number, over: Partial<GitBranch> = {}) =>
  branch(id, { version_number: v, merge_commit_sha: "ab".repeat(20), merged_at: "2026-11-29T18:47:00Z", ...over });

const TREE: GitTree = {
  main_version: 3,
  targets: [{ ...TARGETS[0], current_version: 3, pending_count: 0 }, { ...TARGETS[1], current_version: 2, pending_count: 1 }],
  branches: [
    branch(9, { status: "awaiting_dba", commits: [commit(91, { check_status: "running" })] }),
    merged(8, 3, { reverts_version: 2, applied_on: [1] }),
    merged(7, 2, { reverted_by_version: 3, applied_on: [1, 2],
      commits: [commit(75), commit(74, { lint_findings: 1 }), commit(73), commit(72), commit(71, { check_status: "failed" })] }),
  ],
};

const tree = () => within(screen.getByRole("region", { name: "Árvore" }));

describe("versões (árvore do Git)", () => {
  it("por padrão mostra só as versões e as branches abertas, com reversões", async () => {
    fakeApi([...base, { path: "/git-tree", body: TREE }]);
    renderAt("/versions");
    expect(await screen.findByRole("heading", { name: "Versões" })).toBeInTheDocument();
    expect(tree().getByText("#8 Requisição 8")).toBeInTheDocument();
    expect(tree().getByText("reverte v2")).toBeInTheDocument();
    expect(tree().getByText("revertida em v3")).toBeInTheDocument();
    expect(tree().getByText("#9 Requisição 9")).toBeInTheDocument();       // aberta, com o último commit
    expect(tree().getByText("aguardando DBA")).toBeInTheDocument();
    expect(tree().queryByText("! lint")).not.toBeInTheDocument();          // commits das versões fechados
    expect(tree().queryByText(/clientea\/dev/)).not.toBeInTheDocument();  // bancos só na Matriz e no painel
  });

  it("cada versão abre os commits dela; branch longa mostra 3 e abre o resto", async () => {
    fakeApi([...base, { path: "/git-tree", body: TREE }]);
    renderAt("/versions");
    await userEvent.click(await screen.findByRole("button", { name: "▸ 5 commits" }));
    expect(tree().getByText("! lint")).toBeInTheDocument();
    expect(tree().queryByText("✗ checks")).not.toBeInTheDocument();
    await userEvent.click(tree().getByRole("button", { name: "+ 2 commits" }));
    expect(tree().getByText("✗ checks")).toBeInTheDocument();
    await userEvent.click(tree().getByRole("button", { name: "▾ 5 commits" }));
    expect(tree().queryByText("! lint")).not.toBeInTheDocument();
  });

  it("mostrar todos os commits abre todas as versões", async () => {
    fakeApi([...base, { path: "/git-tree", body: TREE }]);
    renderAt("/versions");
    await userEvent.click(await screen.findByLabelText("mostrar todos os commits"));
    expect(tree().getByText("! lint")).toBeInTheDocument();
    expect(tree().queryByRole("button", { name: /^[▸▾] / })).not.toBeInTheDocument();   // sem o abrir por versão
  });

  it("clicar numa linha mostra a requisição e a contagem de bancos; busca e escopo filtram", async () => {
    fakeApi([...base, { path: "/git-tree", body: TREE }]);
    renderAt("/versions");
    await userEvent.click((await screen.findByText("#7 Requisição 7")).closest("[role=button]")!);
    const panel = screen.getByRole("complementary", { name: "Selecionado" });
    expect(within(panel).getByRole("link", { name: "#7 Requisição 7" })).toHaveAttribute("href", "/requests/7");
    expect(within(panel).getByText("5 (1 reprovado nos checks)")).toBeInTheDocument();
    expect(within(panel).getByText(/Desfeita para a frente pela/)).toBeInTheDocument();
    expect(within(panel).getByText(/Aplicada em/)).toHaveTextContent("Aplicada em 2 de 2 bancos (todos os clientes).");
    expect(within(panel).getByRole("link", { name: "Ver na Matriz →" })).toHaveAttribute("href", "/matrix");
    await userEvent.type(screen.getByLabelText("Buscar na árvore"), "v3");
    expect(tree().queryByText("#7 Requisição 7")).not.toBeInTheDocument();
    expect(tree().getByText("#8 Requisição 8")).toBeInTheDocument();
    await userEvent.clear(screen.getByLabelText("Buscar na árvore"));
    await userEvent.type(screen.getByLabelText("Filtrar por escopo"), "outrocliente");
    expect(await screen.findByText("Nada encontrado.")).toBeInTheDocument();
  });
});
