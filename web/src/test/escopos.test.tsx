import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ScopeAdmin, TargetAdmin } from "../types";
import { BIA, DEV_USERS, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const GESTOR = { ...BIA, can_manage_users: true };
const NOW = "2026-12-05T15:00:00Z";
const banco = (over: Partial<TargetAdmin> = {}): TargetAdmin => ({
  id: 5, client: "flamengo", environment: "dev", wave: 1, is_active: true, host: "host.docker.internal", port: 15100,
  database: "flamengo", username: "hub", has_password: true, from_env: false, created_at: NOW, ...over,
});
const v0 = (scope: string) => ({ id: 1, scope, file_path: `baselines/${scope}.sql`, commit_sha: "a".repeat(40),
  sha256: "b".repeat(64), size_bytes: 1024, created_at: NOW, created_by: "dba-bia" });
const escopo = (name: string, databases = 0): ScopeAdmin => ({ name, created_at: NOW, created_by: "dba-bia", databases, v0: v0(name) });
const base = [{ path: "/me", body: GESTOR }, { path: "/auth/dev-users", body: DEV_USERS },
  { path: /^\/users/, body: { items: [], total: 0, page: 1, per_page: 8 } }];

async function openEscopos() {
  renderAt("/gestao");
  await userEvent.click(await screen.findByRole("tab", { name: "Escopos" }));
  return screen.findByRole("region", { name: "Escopos" });
}

describe("Gestão > Escopos", () => {
  it("cada escopo mostra a v0 fixa (sem ação) e os bancos dele", async () => {
    fakeApi([...base, { path: "/admin/scopes", body: { items: [escopo("whitelabel"), escopo("flamengo", 2)] } },
      { path: "/admin/target-databases", body: { items: [banco(), banco({ id: 6, environment: "prod" })] } }]);
    const p = await openEscopos();
    const wl = await within(p).findByRole("region", { name: "Escopo whitelabel" });
    expect(wl).toHaveTextContent("v0 fixa");
    expect(wl).toHaveTextContent("vale para todos os clientes");
    const fla = within(p).getByRole("region", { name: "Escopo flamengo" });
    const rows = within(fla).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("dev");
    expect(rows[1]).toHaveTextContent("hub@host.docker.internal:15100/flamengo");
    expect(rows[2]).toHaveTextContent("prod");
    expect(within(fla).queryByRole("button", { name: /v0/ })).not.toBeInTheDocument();     // a v0 não muda
  });

  it("novo escopo manda o nome e a v0; depois abre o cadastro de banco nele", async () => {
    const calls = fakeApi([...base, { path: "/admin/scopes", body: { items: [] } },
      { path: "/admin/target-databases", body: { items: [] } },
      { method: "POST", path: "/admin/scopes", status: 201, body: escopo("botafogo") }]);
    const p = await openEscopos();
    const form = within(p).getByRole("form", { name: "Novo escopo" });
    await userEvent.type(within(form).getByLabelText("Nome do escopo"), "botafogo");
    await userEvent.upload(within(form).getByLabelText("Arquivo da v0"),
      new File(["CREATE TABLE iam.member (id bigint);"], "botafogo-prod.sql", { type: "text/plain" }));
    await userEvent.click(within(form).getByRole("button", { name: "Cadastrar escopo" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual(
      { name: "botafogo", sql: "CREATE TABLE iam.member (id bigint);" }));
    expect(await within(p).findByText("Escopo botafogo cadastrado, com a v0. Agora cadastre os bancos dele.")).toBeInTheDocument();
  });

  it("cadastra um banco no escopo: manda o escopo, a conexão e a senha", async () => {
    const calls = fakeApi([...base, { path: "/admin/scopes", body: { items: [escopo("flamengo")] } },
      { path: "/admin/target-databases", body: { items: [] } },
      { method: "POST", path: "/admin/target-databases", status: 201, body: banco({ environment: "prod" }) }]);
    const p = await openEscopos();
    const fla = await within(p).findByRole("region", { name: "Escopo flamengo" });
    await userEvent.click(within(fla).getByRole("button", { name: "+ Banco" }));
    const f = within(fla).getByRole("form", { name: "Cadastrar banco em flamengo" });
    await userEvent.selectOptions(within(f).getByLabelText("Ambiente"), "prod");
    await userEvent.type(within(f).getByLabelText("Host"), "host.docker.internal");
    await userEvent.clear(within(f).getByLabelText("Porta"));
    await userEvent.type(within(f).getByLabelText("Porta"), "15100");
    await userEvent.type(within(f).getByLabelText("Banco"), "flamengo");
    await userEvent.type(within(f).getByLabelText("Usuário"), "hub");
    await userEvent.type(within(f).getByLabelText("Senha"), "s3nha");
    await userEvent.click(within(f).getByRole("button", { name: "Cadastrar banco" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      client: "flamengo", environment: "prod", host: "host.docker.internal", port: 15100, database: "flamengo",
      username: "hub", password: "s3nha" }));
    expect(await within(p).findByText("Banco flamengo/prod cadastrado.")).toBeInTheDocument();
  });

  it("editar sem senha mantém a atual; desativar", async () => {
    const calls = fakeApi([...base, { path: "/admin/scopes", body: { items: [escopo("flamengo", 1)] } },
      { path: "/admin/target-databases", body: { items: [banco()] } },
      { method: "PATCH", path: "/admin/target-databases/5", body: banco({ port: 15101 }) }]);
    const p = await openEscopos();
    const fla = await within(p).findByRole("region", { name: "Escopo flamengo" });
    await userEvent.click(within(fla).getByRole("button", { name: "Editar" }));
    await userEvent.clear(within(fla).getByLabelText("Porta"));
    await userEvent.type(within(fla).getByLabelText("Porta"), "15101");
    await userEvent.click(within(fla).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
      host: "host.docker.internal", port: 15101, database: "flamengo", username: "hub" }));
    await userEvent.click(within(fla).getByRole("button", { name: "Desativar" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH").at(-1)?.body).toEqual({ is_active: false }));
  });
});
