import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, BIA, DEV_USERS, fakeApi, TARGETS } from "./fakeApi";
import { renderAt } from "./render";
import type { GitBranch, MatrixState, Release, VersionMatrix } from "../types";

const base = (me: unknown = ANA) => [{ path: "/me", body: me }, { path: "/auth/dev-users", body: DEV_USERS }];
/** Requisição n na versão 1.n (ou na versão `rel` dada, para juntar duas numa versão só). */
const v = (n: number, scope = "whitelabel", rel = n) =>
  ({ version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope,
    release_id: rel, release_label: `1.${rel}`, jira_key: `DB-${rel}` });
const cells = (states: Record<number, MatrixState>, reasons: Record<number, string> = {}) =>
  Object.entries(states).sort(([a], [b]) => Number(b) - Number(a))
    .map(([n, state]) => ({ version_number: Number(n), state, reason: reasons[Number(n)] ?? null }));

const MATRIX: VersionMatrix = {
  versions: [v(5, "whitelabel", 4), v(4), v(3, "outro"), v(2), v(1)],
  targets: [
    { ...TARGETS[0], current_version: 2, pending_count: 1, cells: cells({ 5: "pending", 4: "failed", 3: "not_applicable", 2: "applied", 1: "applied" }) },
    { ...TARGETS[1], current_version: 1, pending_count: 2,
      cells: cells({ 5: "pending", 4: "blocked", 3: "not_applicable", 2: "running", 1: "applied" }, { 4: "espera dev: falta em clientea/dev" }) },
  ],
};

const closed = (n: number, summary: string) => ({ id: n, label: `1.${n}`, jira_key: `DB-${n}`, jira_summary: summary, scope: "whitelabel",
  status: "closed", requests: [], pending: [], closed_by: "dba-bia", closed_at: "2026-12-11T12:00:00Z" }) as unknown as Release;
const routes = (me?: unknown, matrix: VersionMatrix = MATRIX, branches: Partial<GitBranch>[] = []) => [...base(me),
  { path: "/version-matrix", body: matrix }, { path: /^\/releases(\?|$)/, body: { items: [closed(4, "Telefone no membro")], upcoming: [] } },
  { path: "/git-tree", body: { main_version: 5, targets: [], branches } }];
const list = (name: string) => within(screen.getByRole("list", { name }));
const names = (name: string) => list(name).getAllByRole("link").map((a) => a.getAttribute("href"));

/** `n` clientes com dev e prod; a 1.1 está em todos os dev e só nos `inProd` primeiros prod. */
const many = (n: number, inProd: number): VersionMatrix => ({
  versions: [v(1)],
  targets: Array.from({ length: n }, (_, i) => `cliente-${String(i + 1).padStart(2, "0")}`).flatMap((client, i) => [
    { ...TARGETS[0], id: i * 2 + 1, client, cells: cells({ 1: "applied" }) },
    { ...TARGETS[1], id: i * 2 + 2, client, cells: cells({ 1: i < inProd ? "applied" : "pending" }) },
  ]),
});

describe("versões fechadas", () => {
  it("separa o que ainda está chegando em prod do que já chegou, e troca de ambiente", async () => {
    fakeApi(routes());
    renderAt("/versions");
    expect(await screen.findByRole("heading", { name: "Ainda chegando em prod" })).toBeInTheDocument();
    expect(names("Ainda chegando")).toEqual(["/versions/1.4?env=prod", "/versions/1.2?env=prod"]);
    expect(list("Ainda chegando").getByText("espera a ordem")).toBeInTheDocument();   // 1.4: #14 travada, #15 pendente
    expect(await list("Ainda chegando").findByText(/Telefone no membro/)).toBeInTheDocument();   // o título da demanda
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Ambiente" }), "dev");
    expect(names("Ainda chegando")).toEqual(["/versions/1.4?env=dev"]);
    expect(list("Ainda chegando").getByText("falhou")).toBeInTheDocument();
    expect(names("Já aplicadas")).toContain("/versions/1.2?env=dev");
  });

  it("com um cliente, mostra o banco dele e só as versões que valem para ele; a busca acha pela requisição", async () => {
    fakeApi(routes());
    renderAt("/versions?client=clientea&env=dev");
    expect(await screen.findByRole("heading", { name: "Falta aplicar em clientea/dev" })).toBeInTheDocument();
    expect(screen.getByText("Já aplicadas em clientea/dev")).toBeInTheDocument();
    expect(screen.queryByText("1.3")).not.toBeInTheDocument();   // só do "outro"
    await userEvent.click(screen.getByRole("link", { name: /1\.4/ }));
    await userEvent.click(await screen.findByRole("button", { name: /^prod/ }));
    await userEvent.click(screen.getByRole("link", { name: "Voltar para Versões" }));   // volta com os filtros
    expect(await screen.findByRole("heading", { name: "Falta aplicar em clientea/dev" })).toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar" }), "#12");
    expect(screen.getByText("1.2")).toBeInTheDocument();
    expect(screen.queryByText("1.4")).not.toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar" }), "999");
    expect(screen.getByText("Nada encontrado.")).toBeInTheDocument();
  });

  it("com muitos clientes, resume em quantos bancos chegou", async () => {
    fakeApi(routes(ANA, many(40, 10)));
    renderAt("/versions");
    expect(await screen.findByText("10 de 40 bancos")).toBeInTheDocument();
  });

  it("sem versões avisa; o link antigo da matriz cai aqui", async () => {
    fakeApi(routes(ANA, { versions: [], targets: [] }));
    renderAt("/matrix");
    expect(await screen.findByRole("heading", { name: "Versões" })).toBeInTheDocument();
    expect(await screen.findByText("Nenhuma versão fechada ainda.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Matriz" })).not.toBeInTheDocument();
  });
});

describe("uma versão", () => {
  it("mostra os ambientes, o motivo da trava, as requisições e leva ao deploy com ela escolhida", async () => {
    fakeApi(routes());
    renderAt("/versions/1.4");
    expect(await screen.findByRole("heading", { name: "Falta em 1 banco de prod" })).toBeInTheDocument();
    const bank = screen.getByRole("link", { name: "Abrir o deploy da 1.4 em clientea/prod" });
    expect(bank).toHaveAttribute("href", "/databases/2?to=1.4");
    expect(bank).toHaveTextContent("espera dev");
    expect(bank).toHaveAttribute("title", "espera dev: falta em clientea/dev");
    expect(screen.getByRole("link", { name: "#14 Versão 4" })).toHaveAttribute("href", "/requests/14");
    expect(screen.getByRole("link", { name: "#15 Versão 5" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^dev/ }));
    expect(screen.getByRole("link", { name: "Abrir o deploy da 1.4 em clientea/dev" })).toHaveTextContent("falhou");
    expect(screen.queryByRole("button", { name: "Reverter…" })).not.toBeInTheDocument();   // dev não reverte
  });

  it("com muitos clientes, pagina e busca quem falta", async () => {
    fakeApi(routes(ANA, many(40, 10)));
    renderAt("/versions/1.1");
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
    const { unmount } = renderAt("/versions/1.4");
    await userEvent.click(await screen.findByRole("button", { name: "Reverter…" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Criar" }));
    expect(calls.some((c) => c.method === "POST" && c.path === "/releases/4/revert")).toBe(true);
    unmount();
    fakeApi(routes(BIA, MATRIX, [{ request_id: 30, reverts_release_id: 4, release_id: null, status: "awaiting_checks" }]));
    renderAt("/versions/1.4");
    expect(await screen.findByRole("link", { name: "Reversão em andamento: #30" })).toHaveAttribute("href", "/requests/30");
    expect(screen.queryByRole("button", { name: "Reverter…" })).not.toBeInTheDocument();
  });

  it("versão que não existe avisa", async () => {
    fakeApi(routes());
    renderAt("/versions/9.9");
    expect(await screen.findByText("Versão 9.9 não encontrada.")).toBeInTheDocument();
  });
});
