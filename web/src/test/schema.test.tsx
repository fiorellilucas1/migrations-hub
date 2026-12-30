import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { ScopeSchema } from "../types";
import { ANA, detail, DEV_USERS, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const col = (name: string, type: string, over: object = {}) =>
  ({ name, type, nullable: true, default: null, primary_key: false, identity: false, ...over });
const SCHEMA: ScopeSchema = {
  scope: "whitelabel", main_version: 2, baseline: "whitelabel.dump", taken_at: "2026-12-02T12:00:00Z", schema_order: [],
  schemas: [
    { name: "event", tables: [{ name: "show", columns: [col("id", "bigint", { nullable: false, primary_key: true })], indexes: [], foreign_keys: [] }], sequences: [] },
    { name: "iam", sequences: ["member_code_seq"], tables: [
      { name: "member", columns: [
        col("id", "bigint", { nullable: false, primary_key: true, identity: true }),
        col("name", "character varying(120)", { nullable: false }),
        col("email", "character varying(255)"),
        col("active", "boolean", { nullable: false, default: "true" })],
        indexes: [{ name: "pk_member", columns: ["id"], unique: true, primary: true }], foreign_keys: [] },
      { name: "role", columns: [col("id", "bigint", { nullable: false, primary_key: true }), col("code", "text")],
        indexes: [{ name: "pk_role", columns: ["id"], unique: true, primary: true }], foreign_keys: [] },
    ] },
  ],
};
const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS },
  { path: "/scopes", body: { items: [{ scope: "whitelabel", schema_ready: true }, { scope: "clientea", schema_ready: false }] } },
  { path: "/scopes/whitelabel/schema", body: SCHEMA },
  { method: "POST", path: "/requests/preview", body: { file: { file_path: "x.yaml", content: "" }, errors: [] } }];

async function openTable(schema: string, table: string) {
  renderAt("/requests/new");
  const browser = await screen.findByRole("region", { name: "Schema do escopo" });
  await userEvent.click(within(browser).getByRole("button", { name: `${schema} ›` }));
  await userEvent.click(within(browser).getByRole("button", { name: table }));
  return browser;
}

describe("modo guiado pelo schema (AB1)", () => {
  it("o detalhe da tabela separa colunas, índices e restrições e sequências em abas", async () => {
    fakeApi(base);
    const browser = await openTable("iam", "member");
    const tabs = within(browser).getByRole("tablist", { name: "Partes da tabela" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Colunas 4", "Índices e restrições 1", "Sequências 0"]);
    expect(within(browser).getByRole("button", { name: "▸ email" })).toBeInTheDocument();
    await userEvent.click(within(tabs).getByRole("tab", { name: /Índices e restrições/ }));
    const idx = within(browser).getByRole("table", { name: "Índices e restrições" });
    expect(idx).toHaveTextContent("chave primária");
    expect(idx).toHaveTextContent("pk_member");
    expect(within(browser).queryByRole("button", { name: "▸ email" })).not.toBeInTheDocument();
    await userEvent.click(within(tabs).getByRole("tab", { name: /Sequências/ }));
    expect(within(browser).getByText(/Nenhuma coluna desta tabela usa sequência/)).toBeInTheDocument();
    // o painel do meio continua com as sequências do schema e o botão de criar no cabeçalho de cada lista
    expect(within(browser).getByRole("button", { name: "member_code_seq" })).toBeInTheDocument();
    expect(within(browser).getByRole("button", { name: "Criar sequência" })).toBeInTheDocument();
    expect(within(browser).getByRole("button", { name: "Criar tabela" })).toBeInTheDocument();
  });

  it("escolhe a tabela e a coluna; operações sem sentido ficam desabilitadas com o motivo", async () => {
    const calls = fakeApi([...base, { method: "POST", path: "/requests", status: 201, body: detail() }, { path: "/requests/7", body: detail() }]);
    const browser = await openTable("iam", "member");
    expect(screen.queryByRole("complementary", { name: "Operações disponíveis" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Escopo whitelabel/ })).toBeInTheDocument();
    expect(within(browser).getByRole("heading", { name: "iam.member" })).toBeInTheDocument();
    expect(within(browser).getByRole("button", { name: "+ Chave primária · já tem" })).toBeDisabled();

    await userEvent.click(within(browser).getByText("character varying(255)"));  // a linha inteira abre a coluna
    expect(within(browser).getByRole("button", { name: "▾ email" })).toHaveAttribute("aria-expanded", "true");
    const edit = within(browser).getByRole("generic", { name: "Editar coluna email" });
    expect(within(edit).getByRole("button", { name: "Aplicar à requisição" })).toBeDisabled();  // nada mudou
    await userEvent.click(within(edit).getByRole("checkbox", { name: "Obrigatória (NOT NULL)" }));
    expect(within(edit).getByText("Vai gerar: tornar obrigatória.")).toBeInTheDocument();
    await userEvent.click(within(edit).getByRole("button", { name: "Aplicar à requisição" }));

    // a coluna mostra o estado com a operação aplicada
    expect(within(browser).getByText("alterada")).toBeInTheDocument();
    const aside = screen.getByRole("region", { name: "Nesta requisição" });
    expect(within(aside).getByRole("button", { name: "Tornar email obrigatória (NOT NULL) em iam.member" })).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Título"), "Email obrigatório");
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/requests")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/requests")!.body).toEqual({
      title: "Email obrigatório", scope: "whitelabel", mode: "guided",
      input: { operations: [{ type: "set_not_null", table: "iam.member", column: "email" }] },
    });
  });

  it("a coluna criada aparece como nova e já pode ir num índice; a FK escolhe a tabela no schema", async () => {
    const calls = fakeApi(base);
    const browser = await openTable("iam", "member");
    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    const draft = within(browser).getByRole("generic", { name: "Nova operação" });
    expect(within(draft).queryByLabelText("Tabela da operação 1")).not.toBeInTheDocument();
    await userEvent.type(within(draft).getByLabelText("Nome da coluna"), "phone");
    await userEvent.selectOptions(within(draft).getByLabelText("Tipo da coluna"), "varchar");
    await userEvent.clear(within(draft).getByLabelText("Tamanho do tipo"));
    await userEvent.type(within(draft).getByLabelText("Tamanho do tipo"), "20");
    await userEvent.click(within(draft).getByRole("button", { name: "Adicionar à requisição" }));
    expect(within(browser).getByRole("button", { name: "▸ phone" })).toBeInTheDocument();
    expect(within(browser).getByText("nova")).toBeInTheDocument();

    await userEvent.click(within(browser).getByRole("button", { name: "+ Índice" }));
    const idx = within(browser).getByRole("group", { name: "Colunas da operação 2" });
    await userEvent.click(within(idx).getByRole("checkbox", { name: "phone" }));
    expect(within(browser).getByText("ix_member_phone")).toBeInTheDocument();   // o nome já sai pronto
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));

    await userEvent.click(within(browser).getByRole("button", { name: "+ Chave estrangeira" }));
    await userEvent.selectOptions(within(browser).getByLabelText("Referencia a tabela da operação 3"), "iam.role");
    const refs = within(browser).getByRole("group", { name: "Colunas referenciadas da operação 3" });
    expect(within(refs).getAllByRole("checkbox").map((c) => c.closest("label")!.textContent)).toEqual(["id", "code"]);

    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/preview").at(-1)!.body).toMatchObject({
      input: { operations: [
        { type: "add_column", table: "iam.member", column: { name: "phone", data_type: "varchar(20)" } },
        { type: "create_index", table: "iam.member", columns: ["phone"], name: "ix_member_phone" },
      ] } }));
  });

  it("criar tabela no schema escolhido; a tabela nova aparece na lista", async () => {
    fakeApi(base);
    renderAt("/requests/new");
    const browser = await screen.findByRole("region", { name: "Schema do escopo" });
    await userEvent.click(within(browser).getByRole("button", { name: "iam ›" }));
    await userEvent.click(within(browser).getByRole("button", { name: "Criar tabela" }));
    expect(within(browser).getByLabelText("Schema da operação 1")).toHaveValue("iam.");
    expect(within(browser).getByLabelText("Schema da operação 1")).toBeDisabled();
    const table = within(browser).getByLabelText("Tabela da operação 1");
    expect(table).toHaveValue("");
    await userEvent.type(table, "tag");
    await userEvent.clear(table);  // apagar o nome não tira o schema
    await userEvent.type(table, "tag");
    // a grade: PK é sempre obrigatória; created_at/updated_at entram prontos
    expect(within(browser).getByRole("checkbox", { name: "Chave primária" })).toBeChecked();
    expect(within(browser).getByRole("checkbox", { name: "Obrigatória (NOT NULL)" })).toBeDisabled();
    await userEvent.click(within(browser).getByRole("button", { name: "+ created_at / updated_at" }));
    expect(within(browser).getAllByLabelText("Nome da coluna").map((i) => (i as HTMLInputElement).value)).toEqual(["id", "created_at", "updated_at"]);
    expect(within(browser).getByRole("button", { name: "+ created_at / updated_at" })).toBeDisabled();
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    await userEvent.click(within(browser).getByRole("button", { name: "tag" }));
    expect(within(browser).getByRole("heading", { name: "iam.tag" })).toBeInTheDocument();
  });

  it("o default muda com o tipo: sim/não no boolean, data no date, texto com aspas", async () => {
    const calls = fakeApi(base);
    const browser = await openTable("iam", "member");
    await userEvent.click(within(browser).getByText("boolean"));
    const edit = within(browser).getByRole("generic", { name: "Editar coluna active" });
    expect(within(edit).getByRole("radio", { name: "true" })).toBeChecked();  // o default atual
    await userEvent.click(within(edit).getByRole("radio", { name: "false" }));
    await userEvent.clear(within(edit).getByLabelText("Nome da coluna"));
    await userEvent.type(within(edit).getByLabelText("Nome da coluna"), "is_active");
    expect(within(edit).getByText("Vai gerar: definir default, renomear.")).toBeInTheDocument();
    await userEvent.click(within(edit).getByRole("button", { name: "Aplicar à requisição" }));

    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "born_on");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "date");
    await userEvent.type(within(browser).getByLabelText("Default da coluna"), "2000-01-31");
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));

    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "nick");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "text");
    await userEvent.type(within(browser).getByLabelText("Default da coluna"), "d'avila");
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));

    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/preview").at(-1)!.body).toMatchObject({
      input: { operations: [
        { type: "set_default", table: "iam.member", column: "active", default: "false" },
        { type: "rename_column", table: "iam.member", column: "active", new_name: "is_active" },
        { type: "add_column", column: { name: "born_on", data_type: "date", default: "'2000-01-31'" } },
        { type: "add_column", column: { name: "nick", data_type: "text", default: "'d''avila'" } },
      ] } }));
  });

  it("clicar numa operação da requisição a abre no editor grande, na tabela dela", async () => {
    const calls = fakeApi(base);
    const browser = await openTable("iam", "member");
    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "phone");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "text");
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    await userEvent.click(within(browser).getByRole("button", { name: "event ›" }));  // sai da tabela

    const aside = screen.getByRole("region", { name: "Nesta requisição" });
    await userEvent.click(within(aside).getByRole("button", { name: /Adicionar a coluna phone/ }));
    expect(within(aside).queryByLabelText("Nome da coluna")).not.toBeInTheDocument();  // sem mini editor
    expect(within(browser).getByRole("heading", { name: "iam.member" })).toBeInTheDocument();
    const editor = within(browser).getByRole("generic", { name: "Editar operação 1" });
    const name = within(editor).getByLabelText("Nome da coluna");
    expect(name).toHaveValue("phone");
    await userEvent.clear(name);
    await userEvent.type(name, "mobile");
    await userEvent.click(within(editor).getByRole("button", { name: "Salvar alteração" }));

    expect(within(aside).getAllByRole("button", { name: /Adicionar a coluna/ })).toHaveLength(1);
    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/preview").at(-1)!.body).toMatchObject({
      input: { operations: [{ type: "add_column", table: "iam.member", column: { name: "mobile", data_type: "text" } }] } }));
  });

  it("a busca acha a tabela pelo nome de uma coluna", async () => {
    fakeApi(base);
    renderAt("/requests/new");
    const browser = await screen.findByRole("region", { name: "Schema do escopo" });
    await userEvent.type(within(browser).getByLabelText("Buscar no schema"), "code");
    const tables = within(browser).getByRole("generic", { name: "Tabelas" });
    expect(within(tables).getAllByRole("button").map((b) => b.textContent)).toEqual(["iam.role"]);
  });

  it("a coluna de tabelas estica pela borda e não fica menor que o padrão", async () => {
    fakeApi(base);
    renderAt("/requests/new");
    const handle = await screen.findByRole("separator", { name: "Largura da coluna de tabelas" });
    expect(handle).toHaveAttribute("aria-valuenow", "280");
    handle.focus();
    await userEvent.keyboard("{ArrowRight}{ArrowRight}");
    expect(handle).toHaveAttribute("aria-valuenow", "320");
    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}{ArrowLeft}");
    expect(handle).toHaveAttribute("aria-valuenow", "280");
  });

  it("sem o schema lido, mostra a espera em vez do navegador", async () => {
    fakeApi([...base.filter((r) => r.path !== "/scopes/whitelabel/schema"),
      { path: "/scopes/whitelabel/schema", status: 404, body: { title: "Não encontrado", status: 404, detail: "O schema do escopo whitelabel ainda não foi lido." } }]);
    renderAt("/requests/new");
    const wait = await screen.findByRole("status", { name: "Lendo o schema" });
    await waitFor(() => expect(wait).toHaveTextContent("ainda está sendo lido"));
    expect(screen.queryByRole("region", { name: "Schema do escopo" })).not.toBeInTheDocument();
  });
});
