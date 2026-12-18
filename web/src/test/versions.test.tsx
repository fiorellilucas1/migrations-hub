import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, BIA, DEV_USERS, fakeApi, TARGETS } from "./fakeApi";
import { renderAt } from "./render";
import type { GitBranch, MatrixState, Release, VersionMatrix } from "../types";

const base = (me: unknown = ANA) => [{ path: "/me", body: me }, { path: "/auth/dev-users", body: DEV_USERS }];
/** A versão n da linha do escopo: WL n, ou "outro n". */
const v = (n: number, scope = "whitelabel") =>
  ({ version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope,
    release_id: n, release_label: `${scope === "whitelabel" ? "WL" : scope} ${n}` });
const cells = (states: Record<number, MatrixState>, reasons: Record<number, string> = {}) =>
  Object.entries(states).sort(([a], [b]) => Number(b) - Number(a))
    .map(([n, state]) => ({ version_number: Number(n), state, reason: reasons[Number(n)] ?? null }));

const MATRIX: VersionMatrix = {
  versions: [v(5), v(4), v(3, "outro"), v(2), v(1)],
  targets: [
    { ...TARGETS[0], current_version: 2, pending_count: 1, cells: cells({ 5: "pending", 4: "failed", 3: "not_applicable", 2: "applied", 1: "applied" }) },
    { ...TARGETS[1], current_version: 1, pending_count: 2,
      cells: cells({ 5: "pending", 4: "blocked", 3: "not_applicable", 2: "running", 1: "applied" }, { 4: "espera dev: falta em clientea/dev" }) },
  ],
};

const release = (n: number): Release => ({ id: n, scope: "whitelabel", number: n, label: `WL ${n}`, version_number: n, request_id: 10 + n,
  title: `Versão ${n}`, created_at: "2026-12-11T12:00:00Z", created_by: "dba-bia" });
const routes = (me?: unknown, matrix: VersionMatrix = MATRIX, branches: Partial<GitBranch>[] = []) => [...base(me),
  { path: "/version-matrix", body: matrix }, { path: /^\/releases(\?|$)/, body: { items: [release(4)] } },
  { path: "/git-tree", body: { main_version: 5, targets: [], branches } }];
const list = (name: string) => within(screen.getByRole("list", { name }));
/** O que cada coluna diz de uma versão, na ordem dos ambientes. */
const reach = (label: string) => within(screen.getByRole("link", { name: new RegExp(`^${label}`) }).closest("li")!).getAllByRole("img").map((c) => c.getAttribute("aria-label"));

/** `n` clientes com dev e prod; a WL 1 está em todos os dev e só nos `inProd` primeiros prod. */
const many = (n: number, inProd: number): VersionMatrix => ({
  versions: [v(1)],
  targets: Array.from({ length: n }, (_, i) => `cliente-${String(i + 1).padStart(2, "0")}`).flatMap((client, i) => [
    { ...TARGETS[0], id: i * 2 + 1, client, cells: cells({ 1: "applied" }) },
    { ...TARGETS[1], id: i * 2 + 2, client, cells: cells({ 1: i < inProd ? "applied" : "pending" }) },
  ]),
});

describe("versões", () => {
  it("abre no primeiro cliente; o topo diz a versão de cada banco e leva a ele; a linha abre a versão", async () => {
    localStorage.clear();
    fakeApi(routes());
    renderAt("/versions");
    expect(await screen.findByRole("link", { name: /^WL 5/ })).toHaveAttribute("href", "/versions/WL%205");
    expect(screen.getByRole("combobox", { name: "Cliente" })).toHaveTextContent("clientea");
    expect(screen.getByRole("link", { name: "clientea/dev: 2.0, falta 1" })).toHaveAttribute("href", "/databases/1");
    expect(screen.getByRole("link", { name: "Subir ou desfazer" })).toHaveAttribute("href", "/databases/1");
    expect(reach("WL 4")).toEqual(["dev: falta, falhou", "prod: falta"]);
    expect(reach("WL 2")).toEqual(["dev: aplicada", "prod: falta, rodando"]);
    expect(reach("WL 1")).toEqual(["dev: aplicada", "prod: aplicada"]);
    expect(screen.queryByText("outro 3")).not.toBeInTheDocument();   // de outro cliente
  });

  it("a busca acha pela requisição e a volta da versão mantém os filtros", async () => {
    fakeApi(routes());
    renderAt("/versions");
    await userEvent.type(await screen.findByRole("searchbox", { name: "Buscar" }), "#12");
    expect(screen.getByText("WL 2")).toBeInTheDocument();
    expect(screen.queryByText("WL 4")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: /^WL 2/ }));
    await userEvent.click(await within(screen.getByRole("main")).findByRole("link", { name: "Versões" }));
    expect(await screen.findByRole("searchbox", { name: "Buscar" })).toHaveValue("#12");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar" }), "999");
    expect(screen.getByText("Nada encontrado.")).toBeInTheDocument();
  });

  it("com muitos clientes, escolhe pela lista e lembra o último escolhido", async () => {
    localStorage.clear();
    fakeApi(routes(ANA, many(40, 10)));
    const { unmount } = renderAt("/versions");
    await userEvent.click(await screen.findByRole("combobox", { name: "Cliente" }));
    expect(screen.getByRole("option", { name: "cliente-01" })).toHaveAttribute("aria-selected", "true");
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar cliente" }), "30");
    expect(screen.getAllByRole("option")).toHaveLength(1);
    await userEvent.keyboard("{Enter}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(reach("WL 1")).toEqual(["dev: aplicada", "prod: falta"]);
    unmount();
    renderAt("/versions");
    expect(await screen.findByRole("combobox", { name: "Cliente" })).toHaveTextContent("cliente-30");
  });

  it("sem versões avisa; o link antigo da matriz cai aqui", async () => {
    fakeApi(routes(ANA, { versions: [], targets: [] }));
    renderAt("/matrix");
    expect(await screen.findByRole("heading", { name: "Versões" })).toBeInTheDocument();
    expect(await screen.findByText("Nenhuma versão ainda.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Matriz" })).not.toBeInTheDocument();
  });
});

describe("uma versão", () => {
  it("mostra os ambientes, o motivo da trava, a requisição e leva ao deploy com ela escolhida", async () => {
    fakeApi(routes());
    renderAt("/versions/WL%204");
    expect(await screen.findByRole("heading", { name: "Falta em 1 banco de prod" })).toBeInTheDocument();
    const bank = screen.getByRole("link", { name: "Abrir o deploy da WL 4 em clientea/prod" });
    expect(bank).toHaveAttribute("href", "/databases/2?to=WL%204");
    expect(bank).toHaveTextContent("espera dev");
    expect(bank).toHaveAttribute("title", "espera dev: falta em clientea/dev");
    expect(screen.getByRole("link", { name: "#14 Versão 4" })).toHaveAttribute("href", "/requests/14");
    expect(await screen.findByText(/Aprovada por dba-bia/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^dev/ }));
    expect(screen.getByRole("link", { name: "Abrir o deploy da WL 4 em clientea/dev" })).toHaveTextContent("falhou");
    expect(screen.queryByRole("button", { name: "Reverter…" })).not.toBeInTheDocument();   // dev não reverte
  });

  it("com muitos clientes, pagina e busca quem falta", async () => {
    fakeApi(routes(ANA, many(40, 10)));
    renderAt("/versions/WL%201");
    expect(await screen.findByRole("heading", { name: "Falta em 30 bancos de prod" })).toBeInTheDocument();
    expect(list("Falta em prod").getAllByRole("link")).toHaveLength(12);
    expect(screen.getByText("Já aplicada em 10 de 40")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Próxima" }));
    expect(list("Falta em prod").getByText("cliente-23")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar cliente" }), "40");
    expect(list("Falta em prod").getAllByRole("link")).toHaveLength(1);
    await userEvent.click(screen.getByRole("button", { name: /^dev/ }));
    expect(screen.getByRole("heading", { name: "Já está em todos os bancos de dev" })).toBeInTheDocument();
  });

  it("o DBA reverte depois de confirmar; com a reversão em andamento, mostra o link dela", async () => {
    const calls = fakeApi([...routes(BIA), { method: "POST", path: "/releases/4/revert", body: { id: 30 } }]);
    const { unmount } = renderAt("/versions/WL%204");
    await userEvent.click(await screen.findByRole("button", { name: "Reverter…" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Criar" }));
    expect(calls.some((c) => c.method === "POST" && c.path === "/releases/4/revert")).toBe(true);
    unmount();
    fakeApi(routes(BIA, MATRIX, [{ request_id: 30, reverts_release_id: 4, release_id: null, status: "awaiting_checks" }]));
    renderAt("/versions/WL%204");
    expect(await screen.findByRole("link", { name: "Reversão em andamento: #30" })).toHaveAttribute("href", "/requests/30");
    expect(screen.queryByRole("button", { name: "Reverter…" })).not.toBeInTheDocument();
  });

  it("versão que não existe avisa", async () => {
    fakeApi(routes());
    renderAt("/versions/WL%2099");
    expect(await screen.findByText("Versão WL 99 não encontrada.")).toBeInTheDocument();
  });
});
