import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { TargetAdmin } from "../types";
import { BIA, DEV_USERS, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const GESTOR = { ...BIA, can_manage_users: true };
const NOW = "2026-12-04T15:00:00Z";
const banco = (over: Partial<TargetAdmin> = {}): TargetAdmin => ({
  id: 5, client: "flamengo", environment: "dev", wave: 1, is_active: true, host: "host.docker.internal", port: 15100,
  database: "flamengo", username: "hub", has_password: true, from_env: false, baseline_status: null, baseline_error: null,
  created_at: NOW, ...over,
});
const SCOPES = { items: [{ scope: "whitelabel", schema_ready: true }, { scope: "flamengo", schema_ready: true }] };
const V0 = { id: 1, scope: "whitelabel", file_path: "baselines/whitelabel.sql", commit_sha: "a".repeat(40), sha256: "b".repeat(64),
  size_bytes: 3 * 1024 * 1024, created_at: NOW, created_by: "dba-bia", source: "whitelabel/dev" };
const base = [{ path: "/me", body: GESTOR }, { path: "/auth/dev-users", body: DEV_USERS },
  { path: /^\/users/, body: { items: [], total: 0, page: 1, per_page: 8 } },
  { path: "/scopes", body: SCOPES }, { path: "/baselines", body: { items: [V0] } }];

async function openBancos() {
  renderAt("/gestao");
  await userEvent.click(await screen.findByRole("tab", { name: "Bancos" }));
  return screen.findByRole("region", { name: "Bancos de destino" });
}

describe("Gestão > Bancos", () => {
  it("a v0 fixa só aparece; sem v0, escolhe o banco do cliente (prod primeiro) e tira", async () => {
    const calls = fakeApi([...base, { path: "/admin/target-databases", body: { items: [banco(), banco({ id: 6, environment: "prod" })] } },
      { method: "POST", path: "/admin/target-databases/6/baseline", status: 202, body: banco({ id: 6, environment: "prod", baseline_status: "pending" }) }]);
    const p = await openBancos();
    const v0 = within(await within(p).findByRole("region", { name: "v0 dos escopos" })).getAllByRole("row");
    expect(v0[1]).toHaveTextContent("whitelabel");
    expect(v0[1]).toHaveTextContent("v0 fixa");
    expect(v0[1]).toHaveTextContent("de whitelabel/dev");
    expect(within(v0[1]).queryByRole("button")).not.toBeInTheDocument();       // fixa: sem ação
    expect(v0[2]).toHaveTextContent("sem v0");
    expect(within(v0[2]).getByLabelText("Banco da v0 de flamengo")).toHaveValue("6");   // o de prod
    await userEvent.click(within(v0[2]).getByRole("button", { name: "Tirar a v0" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/admin/target-databases/6/baseline")).toBe(true));
    expect(await within(p).findByText("Tirando a v0 de flamengo a partir de flamengo/prod.")).toBeInTheDocument();
    const rows = within(within(p).getByRole("region", { name: "Bancos cadastrados" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("flamengo/dev");
    expect(rows[1]).toHaveTextContent("hub@host.docker.internal:15100/flamengo");
  });

  it("cadastra: manda a conexão e a senha", async () => {
    const calls = fakeApi([...base, { path: "/admin/target-databases", body: { items: [] } },
      { method: "POST", path: "/admin/target-databases", status: 201, body: banco() }]);
    const p = await openBancos();
    await userEvent.type(within(p).getByLabelText("Cliente"), "flamengo");
    await userEvent.selectOptions(within(p).getByLabelText("Ambiente"), "prod");
    await userEvent.type(within(p).getByLabelText("Host"), "host.docker.internal");
    await userEvent.clear(within(p).getByLabelText("Porta"));
    await userEvent.type(within(p).getByLabelText("Porta"), "15100");
    await userEvent.type(within(p).getByLabelText("Banco"), "flamengo");
    await userEvent.type(within(p).getByLabelText("Usuário"), "hub");
    await userEvent.type(within(p).getByLabelText("Senha"), "s3nha");
    await userEvent.click(within(p).getByRole("button", { name: "Cadastrar" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      client: "flamengo", environment: "prod", host: "host.docker.internal", port: 15100, database: "flamengo",
      username: "hub", password: "s3nha" }));
    expect(await within(p).findByText("Banco flamengo/prod cadastrado.")).toBeInTheDocument();
  });

  it("editar sem senha mantém a atual; desativar", async () => {
    const calls = fakeApi([...base, { path: "/admin/target-databases", body: { items: [banco()] } },
      { method: "PATCH", path: "/admin/target-databases/5", body: banco({ port: 15101 }) }]);
    const p = await openBancos();
    await userEvent.click(await within(p).findByRole("button", { name: "Editar" }));
    await userEvent.clear(within(p).getByLabelText("Porta"));
    await userEvent.type(within(p).getByLabelText("Porta"), "15101");
    await userEvent.click(within(p).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
      host: "host.docker.internal", port: 15101, database: "flamengo", username: "hub" }));
    await userEvent.click(within(p).getByRole("button", { name: "Desativar" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "PATCH").at(-1)?.body).toEqual({ is_active: false }));
  });
});
