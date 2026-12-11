import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ANA, BIA, DEV_USERS, fakeApi } from "./fakeApi";
import { hold } from "./hold";
import { renderAt } from "./render";
import type { GitTree, Release } from "../types";

const TREE: GitTree = { main_version: 3, targets: [], branches: [] };
const NOW = "2026-12-11T12:00:00Z";
const release = (id: number, over: Partial<Release> = {}): Release => ({
  id, scope: "whitelabel", jira_key: "DB-301", jira_summary: "Telefone no membro", status: "open", major: null,
  minor: null, patch: 0, parent_id: null, label: null, created_at: NOW, closed_at: null, closed_by: null,
  requests: [
    { migration_id: 11, request_id: 21, title: "Coluna telefone", version_number: null, merged_at: NOW, requester: "dev-ana" },
    { migration_id: 12, request_id: 22, title: "Índice no telefone", version_number: null, merged_at: NOW, requester: "dev-ana" },
  ], ...over,
});
const CLOSED = release(2, { jira_key: "DB-290", status: "closed", major: 1, minor: 4, label: "1.4", closed_at: NOW, closed_by: "dba-bia" });
const base = (me: unknown) => [{ path: "/me", body: me }, { path: "/auth/dev-users", body: DEV_USERS },
  { path: "/git-tree", body: TREE }];

describe("versões por demanda do Jira", () => {
  it("mostra as abertas com as requisições e as fechadas com o número; dev não fecha", async () => {
    fakeApi([...base(ANA), { path: "/releases", body: { items: [release(1), CLOSED] } }]);
    renderAt("/versions");
    const open = within(await screen.findByRole("generic", { name: "Versão aberta DB-301 whitelabel" }));
    expect(open.getByText("Telefone no membro")).toBeInTheDocument();
    expect(open.getByRole("link", { name: "#22 Índice no telefone" })).toHaveAttribute("href", "/requests/22");
    expect(open.queryByRole("button", { name: /fechar/ })).not.toBeInTheDocument();
    const closed = within(screen.getByRole("generic", { name: "Versões fechadas" }));
    expect(closed.getByText("1.4")).toBeInTheDocument();
    expect(closed.getByText(/fechada por dba-bia/)).toBeInTheDocument();
  });

  it("quem faz merge fecha segurando", async () => {
    const calls = fakeApi([...base(BIA), { path: "/releases", body: { items: [release(1)] } },
      { method: "POST", path: "/releases/1/close", body: { ...release(1), status: "closed", label: "1.5" } }]);
    renderAt("/versions");
    await hold(await screen.findByRole("button", { name: "Segure para fechar (2 requisições)" }));
    expect(calls.some((c) => c.method === "POST" && c.path === "/releases/1/close")).toBe(true);
  });
});
