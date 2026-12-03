import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { UserAdmin } from "../types";
import { ANA, BIA, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const GESTOR = { ...BIA, can_manage_users: true };
const admin = (u: typeof ANA, extra: Partial<UserAdmin> = {}): UserAdmin => ({
  id: u.id, github_id: u.github_id, github_login: u.github_login, name: u.name, role: u.role,
  can_create: u.can_create, can_merge: u.can_merge, can_approve: u.can_approve, can_deploy_dev: u.can_deploy_dev,
  can_deploy_stg: u.can_deploy_stg, can_deploy_prod: u.can_deploy_prod, can_manage_users: u.can_manage_users,
  can_impersonate: false, is_active: u.is_active, is_bootstrap: false, ...extra,
});
const many = (n: number) => Array.from({ length: n }, (_, i) =>
  admin({ ...ANA, id: 100 + i, github_id: 2000 + i, github_login: `dev-${String(i).padStart(2, "0")}`, name: `Dev ${i}` }));

const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/config", body: { mode: "github", org: "org-x" } },
  { path: /^\/requests/, body: { items: [], next_cursor: null } },
];

describe("Gestão", () => {
  it("só gestor vê a aba; os outros voltam para as requisições", async () => {
    fakeApi(base(BIA));
    renderAt("/gestao");
    expect(await screen.findByRole("heading", { name: "Requisições" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Gestão" })).not.toBeInTheDocument();
  });

  it("lista 8 por página, busca e pagina", async () => {
    const users = many(19);
    const calls = fakeApi([...base(GESTOR),
      { path: /^\/users\?page=1&per_page=8$/, body: { items: users.slice(0, 8), total: 19, page: 1, per_page: 8 } },
      { path: /^\/users\?page=2&per_page=8$/, body: { items: users.slice(8, 16), total: 19, page: 2, per_page: 8 } },
      { path: /^\/users\?q=dev-03/, body: { items: [users[3]], total: 1, page: 1, per_page: 8 } },
    ]);
    renderAt("/gestao");
    expect(await screen.findByRole("heading", { name: "Gestão" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Gestão" })).toHaveAttribute("aria-current", "page");
    expect(await screen.findByText("dev-00")).toBeInTheDocument();
    expect(screen.getAllByRole("combobox", { name: /Perfil de/ })).toHaveLength(8);
    expect(screen.getByText("1–8 de 19")).toBeInTheDocument();

    const pager = screen.getByRole("navigation", { name: "Paginação" });
    await userEvent.click(within(pager).getByRole("button", { name: "2" }));
    expect(await screen.findByText("dev-08")).toBeInTheDocument();
    expect(screen.getByText("9–16 de 19")).toBeInTheDocument();

    await userEvent.type(screen.getByRole("searchbox", { name: /Buscar usuário/ }), "dev-03");
    await waitFor(() => expect(screen.getAllByRole("combobox", { name: /Perfil de/ })).toHaveLength(1));
    expect(calls.some((c) => c.path === "/users?q=dev-03&page=1&per_page=8")).toBe(true);
  });

  it("acumula as mudanças e salva tudo num PATCH", async () => {
    const ana = admin(ANA);
    const calls = fakeApi([...base(GESTOR),
      { path: /^\/users\?/, body: { items: [ana, admin(GESTOR)], total: 2, page: 1, per_page: 8 } },
      { method: "PATCH", path: "/users", body: { items: [{ ...ana, can_deploy_dev: true, can_merge: true }] } },
    ]);
    renderAt("/gestao");
    const merge = await screen.findByRole("switch", { name: "Mergear — dev-ana" });
    await userEvent.click(merge);
    await userEvent.click(screen.getByRole("switch", { name: "Deploy em dev — dev-ana" }));
    expect(merge).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("2 alterações não salvas")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Salvar alterações" }));
    await screen.findByText("2 alterações salvas.");
    const patch = calls.find((c) => c.method === "PATCH");
    expect(patch?.body).toEqual({ changes: [{ id: ANA.id, can_merge: true, can_deploy_dev: true }] });
  });

  it("trava o que as regras não deixam mudar e descarta", async () => {
    fakeApi([...base(GESTOR),
      { path: /^\/users\?/, body: { items: [admin(ANA), admin(GESTOR)], total: 2, page: 1, per_page: 8 } }]);
    renderAt("/gestao");
    expect(await screen.findByRole("switch", { name: "Aprovar — dev-ana" })).toBeDisabled();       // só DBA aprova
    expect(screen.getByRole("switch", { name: "Gestor — dba-bia" })).toBeDisabled();             // o próprio gestor
    expect(screen.getByRole("switch", { name: "Ativo — dba-bia" })).toBeDisabled();

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Perfil de dev-ana" }), "viewer");
    expect(screen.getByRole("switch", { name: "Criar — dev-ana" })).toHaveAttribute("aria-checked", "false");
    expect(screen.getByRole("switch", { name: "Criar — dev-ana" })).toBeDisabled();
    expect(screen.getByText("2 alterações não salvas")).toBeInTheDocument();   // perfil e criar

    await userEvent.click(screen.getByRole("button", { name: "Descartar" }));
    expect(screen.getByRole("combobox", { name: "Perfil de dev-ana" })).toHaveValue("dev");
    expect(screen.getByText("Tudo salvo")).toBeInTheDocument();
  });
});
