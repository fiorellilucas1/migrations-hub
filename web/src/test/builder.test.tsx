import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, detail, DEV_USERS, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }];
const PREVIEW = { method: "POST", path: "/requests/preview", body: { file: { file_path: "changelogs/whitelabel/r0_x.yaml", content: "databaseChangeLog:\n- changeSet: {}" }, errors: [] } };

describe("construtor da requisição (modo guiado)", () => {
  it("a paleta abre por categoria e a busca filtra", async () => {
    fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    const palette = await screen.findByRole("complementary", { name: "Operações disponíveis" });
    const tabelas = within(palette).getByText("TABELAS").closest("details")!;
    expect(tabelas).not.toHaveAttribute("open");
    await userEvent.type(within(palette).getByRole("textbox", { name: "Buscar operação" }), "renom");
    expect(within(palette).getAllByRole("button").map((b) => b.textContent))
      .toEqual(["+ Renomear tabela", "+ Renomear coluna", "+ Renomear sequência"]);
  });

  it("adiciona, edita, reordena e remove; o nome em branco vai com a sugestão", async () => {
    const calls = fakeApi([...base, PREVIEW, { method: "POST", path: "/requests", status: 201, body: detail() },
      { path: "/requests/7", body: detail() }]);
    renderAt("/requests/new");
    await userEvent.type(await screen.findByLabelText("Título"), "Índice e renome");
    await userEvent.type(screen.getByRole("textbox", { name: "Buscar operação" }), "índice");
    await userEvent.click(screen.getByRole("button", { name: "+ Criar índice" }));
    await userEvent.type(screen.getByLabelText("Tabela da operação 1"), "iam.member");
    await userEvent.type(screen.getByLabelText("Colunas da operação 1"), "name, created_at");
    expect(screen.getByLabelText("Nome da operação 1")).toHaveAttribute("placeholder", "ix_member_name_created_at");

    await userEvent.type(screen.getByRole("textbox", { name: "Buscar operação" }), "renomear col");
    await userEvent.click(screen.getByRole("button", { name: "+ Renomear coluna" }));
    await userEvent.type(screen.getByLabelText("Tabela da operação 2"), "iam.member");
    await userEvent.type(screen.getByLabelText("Coluna da operação 2"), "name");
    await userEvent.type(screen.getByLabelText("Novo nome da operação 2"), "nome");

    // linhas fechadas viram frases; a 2 sobe para o primeiro lugar
    expect(screen.getByRole("button", { name: "Criar índice em iam.member (name, created_at)" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Subir operação 2" }));
    const rows = screen.getAllByRole("button", { expanded: false }).concat(screen.getAllByRole("button", { expanded: true }));
    expect(rows.map((r) => r.textContent)).toContain("Renomear a coluna name para nome em iam.member");

    await userEvent.click(screen.getByRole("button", { name: "+ Tornar obrigatória" }));
    await userEvent.click(screen.getByRole("button", { name: "Remover operação 3" }));
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));

    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/requests")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/requests")!.body).toEqual({
      title: "Índice e renome", scope: "whitelabel", mode: "guided", input: { operations: [
        { type: "rename_column", table: "iam.member", column: "name", new_name: "nome" },
        { type: "create_index", table: "iam.member", columns: ["name", "created_at"], name: "ix_member_name_created_at", unique: false },
      ] },
    });
  });

  it("os erros da geração aparecem antes de enviar (sem mostrar o arquivo)", async () => {
    const calls = fakeApi([...base, { method: "POST", path: "/requests/preview",
      body: { file: null, errors: ["operação 1 (rename_table): tabela 'X' inválida"] } }]);
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("button", { name: "+ Renomear tabela" }));
    await userEvent.type(screen.getByLabelText("Tabela da operação 1"), "X");
    const box = await screen.findByLabelText("Problemas na requisição");
    expect(within(box).getByText("operação 1 (rename_table): tabela 'X' inválida")).toBeInTheDocument();
    expect(screen.queryByText(/YAML · Liquibase/)).not.toBeInTheDocument();
    expect(calls.filter((c) => c.path === "/requests/preview").at(-1)!.body).toMatchObject({
      title: "prévia", mode: "guided", input: { operations: [{ type: "rename_table", table: "X", new_name: "" }] },
    });
  });

  it("sem operação, não envia", async () => {
    fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    expect(await screen.findByRole("button", { name: "Criar requisição" })).toBeDisabled();
    expect(screen.getByText("Escolha uma operação na lista à esquerda.")).toBeInTheDocument();
  });

  it("corrigir abre o construtor em rota própria e volta para o detalhe", async () => {
    const calls = fakeApi([...base, PREVIEW, { path: "/requests/7", body: detail({ status: "rejected" }) },
      { method: "PATCH", path: "/requests/7", body: detail({ status: "awaiting_publish" }) }]);
    renderAt("/requests/7/edit");
    expect(await screen.findByRole("heading", { name: /Corrigir #7/ })).toBeInTheDocument();
    expect(screen.queryByRole("radiogroup", { name: "Modo" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Adicionar a coluna email/ }));
    await userEvent.clear(screen.getByLabelText("Nome da coluna"));
    await userEvent.type(screen.getByLabelText("Nome da coluna"), "email2");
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
    expect(screen.queryByRole("complementary", { name: "Operações disponíveis" })).not.toBeInTheDocument();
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

  it("a coluna da direita tem o formulário e o botão, sem a prévia do arquivo", async () => {
    fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    const button = await screen.findByRole("button", { name: "Criar requisição" });
    const title = screen.getByLabelText("Título");
    expect(title.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Prévia do changeset" })).not.toBeInTheDocument();
  });
});

