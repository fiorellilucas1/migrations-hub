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
  database: "flamengo", username: "hub", has_password: true, from_env: false, baseline_status: "ok", baseline_error: null,
  baseline_requested_at: null, baseline_at: NOW, created_at: NOW, scope: "flamengo:dev", baseline_commit: "a".repeat(40),
  ...over,
});
const base = [{ path: "/me", body: GESTOR }, { path: "/auth/dev-users", body: DEV_USERS },
  { path: /^\/users/, body: { items: [], total: 0, page: 1, per_page: 8 } }];

async function openBancos() {
  renderAt("/gestao");
  await userEvent.click(await screen.findByRole("tab", { name: "Bancos" }));
  return screen.findByRole("region", { name: "Bancos de destino" });
}

describe("Gestão > Bancos", () => {
  it("lista os bancos com o escopo, a conexão (sem senha) e a v0", async () => {
    fakeApi([...base, { path: "/admin/target-databases", body: { items: [
      banco(), banco({ id: 6, environment: "prod", scope: "flamengo:prod", baseline_status: "error",
        baseline_error: "RuntimeError: pg_dump falhou: connection refused" })] } }]);
    const p = await openBancos();
    const rows = within(within(p).getByRole("region", { name: "Bancos cadastrados" })).getAllByRole("row");
    expect(rows[1]).toHaveTextContent("flamengo:dev");
    expect(rows[1]).toHaveTextContent("hub@host.docker.internal:15100/flamengo");
    expect(within(rows[1]).getByText(/^v0 de /)).toBeInTheDocument();
    expect(rows[2]).toHaveTextContent("pg_dump falhou: connection refused");
  });

  it("cadastra: manda a conexão e a senha, e a v0 entra na fila", async () => {
    const calls = fakeApi([...base, { path: "/admin/target-databases", body: { items: [] } },
      { method: "POST", path: "/admin/target-databases", status: 201, body: banco({ baseline_status: "pending" }) }]);
    const p = await openBancos();
    await userEvent.type(within(p).getByLabelText("Cliente"), "flamengo");
    await userEvent.selectOptions(within(p).getByLabelText("Ambiente"), "prod");
    await userEvent.type(within(p).getByLabelText("Host"), "host.docker.internal");
    await userEvent.clear(within(p).getByLabelText("Porta"));
    await userEvent.type(within(p).getByLabelText("Porta"), "15100");
    await userEvent.type(within(p).getByLabelText("Banco"), "flamengo");
    await userEvent.type(within(p).getByLabelText("Usuário"), "hub");
    await userEvent.type(within(p).getByLabelText("Senha"), "s3nha");
    await userEvent.clear(within(p).getByLabelText("Onda"));
    await userEvent.type(within(p).getByLabelText("Onda"), "2");
    await userEvent.click(within(p).getByRole("button", { name: "Cadastrar e tirar a v0" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      client: "flamengo", environment: "prod", host: "host.docker.internal", port: 15100, database: "flamengo",
      username: "hub", password: "s3nha", wave: 2 }));
    expect(await within(p).findByText("Banco flamengo/prod cadastrado: tirando a v0.")).toBeInTheDocument();
  });

  it("editar sem senha mantém a atual; tirar a v0 de novo", async () => {
    const calls = fakeApi([...base, { path: "/admin/target-databases", body: { items: [banco()] } },
      { method: "PATCH", path: "/admin/target-databases/5", body: banco({ port: 15101 }) },
      { method: "POST", path: "/admin/target-databases/5/baseline", status: 202, body: banco({ baseline_status: "pending" }) }]);
    const p = await openBancos();
    await userEvent.click(await within(p).findByRole("button", { name: "Editar" }));
    await userEvent.clear(within(p).getByLabelText("Porta"));
    await userEvent.type(within(p).getByLabelText("Porta"), "15101");
    await userEvent.click(within(p).getByRole("button", { name: "Salvar" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
      host: "host.docker.internal", port: 15101, database: "flamengo", username: "hub", wave: 1 }));
    await userEvent.click(within(p).getByRole("button", { name: "Tirar a v0 de novo" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/admin/target-databases/5/baseline")).toBe(true));
  });
});
