import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, detail, DEV_USERS, fakeApi, SCHEMA_MIN, SCHEMA_ROUTE } from "./fakeApi";
import { renderAt } from "./render";

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }, SCHEMA_ROUTE];
const PREVIEW = { method: "POST", path: "/requests/preview", body: { file: { file_path: "changelogs/whitelabel-dev/r0_x.yaml", content: "databaseChangeLog:\n- changeSet: {}" }, errors: [] } };

describe("construtor da requisição (modo guiado)", () => {
  it("o seletor de escopo: whitelabel e os clientes, quantos bancos cada um cobre, busca e teclado", async () => {
    const items = ["whitelabel", "botafogo", "flamengo"].map((scope) => ({ scope, schema_ready: scope !== "botafogo" }));
    const targets = [{ id: 1, client: "flamengo", environment: "dev" }, { id: 2, client: "flamengo", environment: "prod" },
      { id: 3, client: "botafogo", environment: "dev" }].map((t) => ({ ...t, wave: 1, is_active: true, current_version: null, pending_count: 0 }));
    fakeApi([...base, { path: "/scopes", body: { items } }, { path: "/target-databases", body: { items: targets } }, PREVIEW]);
    renderAt("/requests/new");
    const button = await screen.findByRole("button", { name: /Escopo whitelabel/ });
    await waitFor(() => expect(button).toHaveTextContent("todos os clientes · 3 bancos"));
    await userEvent.click(button);
    const list = screen.getByRole("listbox", { name: "Escopos" });
    const groups = within(list).getAllByRole("group").map((g) => [g.getAttribute("aria-label"),
      within(g).getAllByRole("option").map((o) => o.textContent)]);
    expect(groups).toEqual([
      ["Whitelabel", ["whitelabeltodos os clientes3 bancos"]],
      ["Clientes", ["botafogoo cliente botafogo · lendo o schema…1 banco", "flamengoo cliente flamengo2 bancos"]],
    ]);
    expect(within(list).getByRole("option", { name: /^whitelabel/ })).toHaveAttribute("aria-selected", "true");
    await userEvent.type(screen.getByLabelText("Buscar escopo"), "fla");
    expect(within(list).getAllByRole("option").map((o) => o.textContent)).toEqual(["flamengoo cliente flamengo2 bancos"]);
    await userEvent.keyboard("{Enter}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Escopo flamengo/ })).toHaveTextContent("o cliente flamengo · 2 bancos");
    await userEvent.click(screen.getByRole("button", { name: /Escopo flamengo/ }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });

  it("sem o schema lido, mostra a espera e abre sozinho quando fica pronto", async () => {
    const route = { path: "/scopes/whitelabel/schema", status: 404, body: { title: "Não encontrado", status: 404,
      detail: "O schema do escopo whitelabel ainda não foi lido." } as unknown };
    fakeApi([{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }, route, PREVIEW]);
    renderAt("/requests/new");
    const wait = await screen.findByRole("status", { name: "Lendo o schema" });
    await waitFor(() => expect(wait).toHaveTextContent("ainda está sendo lido"));
    expect(screen.queryByRole("complementary", { name: "Operações disponíveis" })).not.toBeInTheDocument();
    Object.assign(route, { status: 200, body: SCHEMA_MIN });      // o checker terminou de ler
    expect(await screen.findByRole("region", { name: "Schema do escopo" }, { timeout: 5000 })).toBeInTheDocument();
  });

  it("adiciona pelo schema, reordena e remove na lista da requisição", async () => {
    const calls = fakeApi([...base, PREVIEW, { method: "POST", path: "/requests", status: 201, body: detail() },
      { path: "/requests/7", body: detail() }]);
    renderAt("/requests/new");
    await userEvent.type(await screen.findByLabelText("Título"), "Coluna e índice");
    const browser = await screen.findByRole("region", { name: "Schema do escopo" });
    await userEvent.click(within(browser).getByRole("button", { name: "iam ›" }));
    await userEvent.click(within(browser).getByRole("button", { name: "member" }));
    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "phone");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "text");
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    await userEvent.click(within(browser).getByRole("button", { name: "+ Índice" }));
    await userEvent.click(within(within(browser).getByRole("group", { name: "Colunas da operação 2" })).getByRole("checkbox", { name: "name" }));
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));

    await userEvent.click(screen.getByRole("button", { name: "Subir operação 2" }));
    await userEvent.click(within(browser).getByRole("button", { name: "+ Índice" }));
    await userEvent.click(within(within(browser).getByRole("group", { name: "Colunas da operação 3" })).getByRole("checkbox", { name: "id" }));
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    await userEvent.click(screen.getByRole("button", { name: "Remover operação 3" }));
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/requests")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/requests")!.body).toMatchObject({
      title: "Coluna e índice", scope: "whitelabel", mode: "guided", input: { operations: [
        { type: "create_index", table: "iam.member", columns: ["name"], name: "ix_member_name" },
        { type: "add_column", table: "iam.member", column: { name: "phone", data_type: "text" } },
      ] },
    });
  });

  it("os erros da geração aparecem antes de enviar (sem mostrar o arquivo)", async () => {
    fakeApi([...base, { path: "/requests/7", body: detail({ status: "rejected" }) },
      { method: "POST", path: "/requests/preview", body: { file: null, errors: ["operação 1 (add_column): tipo inválido"] } }]);
    renderAt("/requests/7/edit");
    const box = await screen.findByLabelText("Problemas na requisição");
    expect(within(box).getByText("Corrija a operação 1 para enviar.")).toBeInTheDocument();
    // O motivo fica no cartão da operação, sem o prefixo técnico.
    expect(within(screen.getByRole("region", { name: "Nesta requisição" })).getByText("tipo inválido")).toBeInTheDocument();
    expect(screen.queryByText(/operação 1 \(add_column\)/)).not.toBeInTheDocument();
    expect(screen.queryByText(/YAML · Liquibase/)).not.toBeInTheDocument();
  });

  it("sem operação, não envia", async () => {
    fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    expect(await screen.findByRole("button", { name: "Criar requisição" })).toBeDisabled();
  });

  it("corrigir abre o construtor em rota própria e volta para o detalhe", async () => {
    const calls = fakeApi([...base, PREVIEW, { path: "/requests/7", body: detail({ status: "rejected" }) },
      { method: "PATCH", path: "/requests/7", body: detail({ status: "awaiting_publish" }) }]);
    renderAt("/requests/7/edit");
    expect(await screen.findByRole("heading", { name: /Corrigir #7/ })).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup", { name: "Modo" })).not.toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: /Adicionar a coluna email/ }));
    const editor = await screen.findByRole("generic", { name: "Editar operação 1" });
    await userEvent.clear(within(editor).getByLabelText("Nome da coluna"));
    await userEvent.type(within(editor).getByLabelText("Nome da coluna"), "email2");
    await userEvent.click(within(editor).getByRole("button", { name: "Salvar alteração" }));
    await userEvent.click(screen.getByRole("button", { name: "Salvar correção" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({
      input: { operations: [{ type: "add_column", column: { name: "email2" } }] } });
    expect(await screen.findByRole("heading", { name: /#7 Adicionar email em member/ })).toBeInTheDocument();
  });
});

describe("modo SQL", () => {
  it("abas SQL e Rollback com o número de linhas; lado a lado mostra os dois; Tab insere espaços", async () => {
    const calls = fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    const sql = screen.getByRole("textbox", { name: "SQL" });
    await userEvent.type(sql, "CREATE TABLE a (id int);{enter}SELECT 1;");
    expect(screen.getByRole("tab", { name: /^SQL/ })).toHaveTextContent("SQL 2");
    await userEvent.type(sql, "{tab}x");
    expect(sql).toHaveValue("CREATE TABLE a (id int);\nSELECT 1;  x");
    expect(screen.queryByRole("textbox", { name: /Rollback/ })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Lado a lado" }));
    expect(screen.getByRole("textbox", { name: "SQL" })).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: /Rollback/ }), "DROP TABLE a;");
    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/preview").at(-1)!.body)
      .toMatchObject({ mode: "sql", input: { rollback_sql: "DROP TABLE a;" } }));
  });

  it("SQL vazio não pede prévia nem avisa; só cobra ao clicar em Criar", async () => {
    const calls = fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    await userEvent.type(screen.getByLabelText("Título"), "Teste");
    await new Promise((r) => setTimeout(r, 500));
    expect(calls.some((c) => c.path === "/requests/preview")).toBe(false);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Falta o SQL e o rollback da migration.");
    expect(calls.some((c) => c.method === "POST" && c.path === "/requests")).toBe(false);
  });

  it("o que foi preenchido volta ao sair e voltar para a tela; Limpar apaga", async () => {
    fakeApi([...base, PREVIEW]);
    const first = renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    await userEvent.type(screen.getByLabelText("Título"), "Rascunho");
    await userEvent.type(screen.getByRole("textbox", { name: "SQL" }), "SELECT 1;");
    first.unmount();
    renderAt("/requests/new");
    expect(await screen.findByRole("textbox", { name: "SQL" })).toHaveValue("SELECT 1;");
    expect(screen.getByLabelText("Título")).toHaveValue("Rascunho");
    expect(screen.getByText(/Rascunho recuperado/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Limpar" }));
    expect(screen.getByLabelText("Título")).toHaveValue("");
    expect(localStorage.getItem(`hub:rascunho-requisicao:${ANA.id}`)).toBeNull();
  });

  it("a coluna da direita tem o formulário e o botão, sem a prévia do arquivo", async () => {
    fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    const button = await screen.findByRole("button", { name: "Criar requisição" });
    const title = screen.getByLabelText("Título");
    expect(title.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Prévia do changeset" })).not.toBeInTheDocument();
  });
});

