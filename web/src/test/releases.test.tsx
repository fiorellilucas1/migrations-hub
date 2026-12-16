import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, BIA, DEV_USERS, fakeApi } from "./fakeApi";
import { hold } from "./hold";
import { renderAt } from "./render";
import type { Release } from "../types";

const NOW = "2026-12-11T12:00:00Z";
const release = (id: number, over: Partial<Release> = {}): Release => ({
  id, scope: "whitelabel", jira_key: "DB-301", jira_summary: "Telefone no membro", status: "open", major: null,
  minor: null, patch: 0, parent_id: null, parent_label: null, label: null, close_error: null, pending: [], created_at: NOW, closed_at: null, closed_by: null,
  requests: [
    { migration_id: 11, request_id: 21, title: "Coluna telefone", version_number: null, merged_at: NOW, requester: "dev-ana" },
    { migration_id: 12, request_id: 22, title: "Índice no telefone", version_number: null, merged_at: NOW, requester: "dev-ana" },
  ], ...over,
});
const CLOSED = release(2, { jira_key: "DB-290", status: "closed", major: 1, minor: 4, label: "1.4", closed_at: NOW, closed_by: "dba-bia" });
const base = (me: unknown) => [{ path: "/me", body: me }, { path: "/auth/dev-users", body: DEV_USERS },
  { path: "/version-matrix", body: { versions: [], targets: [] } }];

describe("versões por demanda do Jira", () => {
  it("mostra as abertas com as requisições, sem as fechadas; dev não fecha", async () => {
    fakeApi([...base(ANA), { path: "/releases", body: { items: [release(1), CLOSED], upcoming: [] } }]);
    renderAt("/versions?tab=preparo");
    const open = within(await screen.findByRole("group", { name: "Versão aberta DB-301 whitelabel" }));
    expect(open.getByText("Telefone no membro")).toBeInTheDocument();
    expect(open.getByRole("link", { name: "#22 Índice no telefone" })).toHaveAttribute("href", "/requests/22");
    expect(open.queryByRole("button", { name: /fechar/ })).not.toBeInTheDocument();
    expect(open.getByText("2 aprovadas")).toBeInTheDocument();
    expect(screen.queryByText("DB-290")).not.toBeInTheDocument();
    await userEvent.click(open.getByRole("button", { name: /Telefone no membro/ }));   // fecha a linha
    expect(open.queryByRole("link", { name: "#22 Índice no telefone" })).not.toBeInTheDocument();
  });

  it("quem faz merge fecha segurando", async () => {
    const calls = fakeApi([...base(BIA), { path: "/releases", body: { items: [release(1)], upcoming: [] } },
      { method: "POST", path: "/releases/1/close", body: { ...release(1), status: "closed", label: "1.5" } }]);
    renderAt("/versions?tab=preparo");
    await hold(await screen.findByRole("button", { name: "Segure para fechar (2 requisições)" }));
    expect(calls.find((c) => c.method === "POST" && c.path === "/releases/1/close")?.body).toEqual({ leave_pending: false });
  });

  it("com requisição em andamento, só fecha depois de confirmar que ela fica para um patch", async () => {
    const pending = [{ request_id: 23, title: "Trigger do telefone", status: "awaiting_dba" as const, requester: "dev-ana" }];
    const calls = fakeApi([...base(BIA), { path: "/releases", body: { items: [release(1, { pending })], upcoming: [] } },
      { method: "POST", path: "/releases/1/close", body: release(1, { status: "closing" }) }]);
    renderAt("/versions?tab=preparo");
    expect(await screen.findByRole("link", { name: "#23 Trigger do telefone" })).toBeInTheDocument();
    const button = screen.getByRole("button", { name: "Segure para fechar (2 requisições)" });
    expect(button).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /Fechar sem a que está em andamento/ }));
    await hold(button);
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ leave_pending: true });
  });

  it("o DBA tira uma requisição da versão aberta, com motivo", async () => {
    const calls = fakeApi([...base(BIA), { path: "/releases", body: { items: [release(1)], upcoming: [] } },
      { method: "POST", path: "/releases/1/requests/22/remove", body: {} }]);
    renderAt("/versions?tab=preparo");
    await userEvent.click(await screen.findByText("Tirar uma requisição da versão"));
    const button = screen.getByRole("button", { name: "Segure para tirar da versão" });
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Requisição para tirar" }), "22");
    expect(button).toBeDisabled();
    await userEvent.type(screen.getByRole("textbox", { name: "Motivo para tirar" }), "Conflita com a 1.4");
    await hold(button);
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ reason: "Conflita com a 1.4" });
  });

  it("mostra a versão em teste, o motivo de não ter fechado, o patch e a demanda sem nada aprovado", async () => {
    fakeApi([...base(BIA), { path: "/releases", body: {
      items: [release(1, { status: "closing" }), release(3, { jira_key: "DB-305", close_error: "aplicar: coluna já existe" }),
        release(4, { jira_key: "DB-290", parent_id: 2, parent_label: "1.4", patch: 1 })],
      upcoming: [{ jira_key: "DB-310", jira_summary: "Outra", scope: "clientea",
        pending: [{ request_id: 30, title: "Nova tabela", status: "checking", requester: "dev-ana" }] }] } }]);
    renderAt("/versions?tab=preparo");
    const testing = within(await screen.findByRole("group", { name: "Versão aberta DB-301 whitelabel" }));
    expect(testing.getByText("testando para fechar…")).toBeInTheDocument();
    expect(testing.queryByRole("button", { name: /^Segure para fechar/ })).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Não fechou. aplicar: coluna já existe");
    expect(screen.getByText("patch da 1.4")).toBeInTheDocument();
    const next = within(screen.getByRole("group", { name: "Sem aprovadas DB-310 clientea" }));
    expect(next.getByText("1 em andamento")).toBeInTheDocument();
    await userEvent.click(next.getByRole("button", { name: /Outra/ }));
    expect(next.getByRole("link", { name: "#30 Nova tabela" })).toBeInTheDocument();
    expect(next.queryByRole("button", { name: /fechar/ })).not.toBeInTheDocument();
  });
});
