import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { pageNumbers } from "../components/Pager";
import { effective } from "../components/guided/schema";
import type { GuidedOp, ScopeSchema } from "../types";
import { ANA, BIA, checkRun, detail, DEV_USERS, fakeApi, request, SCHEMA_MIN, SCHEMA_ROUTE } from "./fakeApi";
import { renderAt } from "./render";

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }, SCHEMA_ROUTE];
const PREVIEW = { method: "POST", path: "/requests/preview", body: { file: { file_path: "x.yaml", content: "" }, errors: [] } };
const posts = (calls: { method: string; path: string }[]) => calls.filter((c) => c.method === "POST" && c.path === "/requests");

async function openMember() {
  renderAt("/requests/new");
  const browser = await screen.findByRole("region", { name: "Schema do escopo" });
  await userEvent.click(within(browser).getByRole("button", { name: "member" }));
  return browser;
}

describe("operação aberta e ainda não adicionada", () => {
  it("Enter num campo do schema não envia a requisição; Criar avisa em vez de deixar a operação para trás", async () => {
    const calls = fakeApi([...base, PREVIEW, { method: "POST", path: "/requests", status: 201, body: detail() }]);
    const browser = await openMember();
    await userEvent.type(screen.getByLabelText("Título"), "Dois campos");
    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "phone");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "text");
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));

    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "fax{Enter}");
    await userEvent.type(within(browser).getByLabelText("Buscar no schema"), "mem{Enter}");
    expect(posts(calls)).toHaveLength(0);

    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("ainda não foi adicionada");
    expect(posts(calls)).toHaveLength(0);
    await userEvent.click(within(browser).getByRole("button", { name: "Cancelar" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
  });
});

describe("default conforme o tipo", () => {
  it("uuid tem o atalho gen_random_uuid(), sem virar texto; trocar o tipo tira o default que não serve mais", async () => {
    const calls = fakeApi([...base, PREVIEW]);
    const browser = await openMember();
    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "ext");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "text");
    await userEvent.type(within(browser).getByLabelText("Default da coluna"), "abc");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "integer");
    expect(within(browser).getByLabelText("Default da coluna")).toHaveValue(null);
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "uuid");
    await userEvent.click(within(browser).getByRole("checkbox", { name: "gen_random_uuid()" }));
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/preview").at(-1)?.body).toMatchObject({
      input: { operations: [{ column: { name: "ext", data_type: "uuid", default: "gen_random_uuid()" } }] } }));
  });
});

describe("modo da requisição", () => {
  it("trocar de modo e voltar não apaga o que foi escrito", async () => {
    fakeApi([...base, PREVIEW]);
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    await userEvent.type(screen.getByRole("textbox", { name: "SQL" }), "SELECT 1;");
    await userEvent.click(screen.getByRole("radio", { name: "Guiado" }));
    await userEvent.click(screen.getByRole("radio", { name: "SQL" }));
    expect(screen.getByRole("textbox", { name: "SQL" })).toHaveValue("SELECT 1;");
  });
});

describe("prévia", () => {
  it("a resposta atrasada de uma prévia antiga não cobre a mais nova", async () => {
    fakeApi([...base]);
    const original = vi.mocked(globalThis.fetch).getMockImplementation()!;
    const replies: ((errors: string[]) => void)[] = [];
    vi.mocked(globalThis.fetch).mockImplementation((input, init) => String(input).endsWith("/requests/preview")
      ? new Promise((ok) => { replies.push((errors) => ok(new Response(JSON.stringify({ file: errors.length ? null : { file_path: "x", content: "" }, errors })))); })
      : original(input, init));
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    await userEvent.click(screen.getByRole("button", { name: "Lado a lado" }));
    await userEvent.type(screen.getByRole("textbox", { name: "SQL" }), "a");
    await userEvent.type(screen.getByRole("textbox", { name: /Rollback/ }), "b");
    await waitFor(() => expect(replies).toHaveLength(1));
    await userEvent.type(screen.getByRole("textbox", { name: "SQL" }), "c");
    await waitFor(() => expect(replies).toHaveLength(2));
    await act(async () => { replies[1]([]); });
    await act(async () => { replies[0](["erro da prévia antiga"]); });
    expect(screen.queryByText("erro da prévia antiga")).not.toBeInTheDocument();
  });
});

describe("falha passageira da API", () => {
  it("o detalhe continua na tela, avisa e se recupera sozinho", async () => {
    const running = detail({ status: "checking" });
    running.migrations[0].check_runs = [checkRun({ status: "running", result: null })];
    const route = { path: "/requests/7", status: 200, body: running as unknown };
    fakeApi([{ path: "/me", body: BIA }, { path: "/auth/dev-users", body: DEV_USERS }, route]);
    renderAt("/requests/7");
    await screen.findByRole("heading", { name: /#7/ });
    Object.assign(route, { status: 502, body: { title: "Fora do ar", status: 502 } });
    expect(await screen.findByText(/Não deu para atualizar/, {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /#7/ })).toBeInTheDocument();
    Object.assign(route, { status: 200, body: detail() });
    await waitFor(() => expect(screen.queryByText(/Não deu para atualizar/)).not.toBeInTheDocument(), { timeout: 4000 });
  }, 12000);
});

describe("lista de requisições", () => {
  it("os filtros vêm do endereço, a busca vai para a API e a lista vazia só aparece depois da resposta", async () => {
    const calls = fakeApi([...base, { path: /^\/requests\?/, body: { items: [request()], next_cursor: null } }]);
    renderAt("/requests?status=awaiting_dba&mine=1&q=email");
    expect(await screen.findByRole("combobox", { name: "Filtrar por status" })).toHaveTextContent("aguardando DBA");
    expect(screen.getByRole("checkbox", { name: "Só as minhas" })).toBeChecked();
    expect(screen.queryByText(/Nenhuma requisição/)).not.toBeInTheDocument();
    await screen.findByRole("link", { name: "Adicionar email em member" });
    expect(calls.find((c) => c.path.startsWith("/requests?"))!.path).toBe("/requests?status=awaiting_dba&mine=true&q=email&limit=20");
    await userEvent.clear(screen.getByRole("searchbox", { name: "Buscar requisição" }));
    await waitFor(() => expect(calls.at(-1)!.path).toBe("/requests?status=awaiting_dba&mine=true&limit=20"));
  });
});

describe("busca e filtro juntos", () => {
  it("marcar um filtro logo depois de digitar não perde nenhum dos dois", async () => {
    const calls = fakeApi([...base, { path: /^\/requests\?/, body: { items: [], next_cursor: null } }]);
    renderAt("/requests");
    await userEvent.type(await screen.findByRole("searchbox", { name: "Buscar requisição" }), "x");
    await userEvent.click(screen.getByRole("checkbox", { name: "Só as minhas" }));
    await waitFor(() => expect(calls.at(-1)!.path).toBe("/requests?mine=true&q=x&limit=20"));
    expect(screen.getByRole("checkbox", { name: "Só as minhas" })).toBeChecked();
  });
});

describe("schema com as operações da requisição", () => {
  it("renomear coluna e tabela acompanha índices e chaves estrangeiras", () => {
    const s = structuredClone(SCHEMA_MIN) as unknown as ScopeSchema;
    s.schemas[0].tables.push({ name: "login", columns: [], indexes: [],
      foreign_keys: [{ name: "fk", columns: ["member_id"], references_table: "iam.member", references_columns: ["id"] }] });
    const eff = effective(s, [{ type: "rename_column", table: "iam.member", column: "id", new_name: "codigo" },
      { type: "rename_table", table: "iam.member", new_name: "membro" }] as GuidedOp[]);
    expect(eff.tables.find((t) => t.name === "membro")!.indexes[0].columns).toEqual(["codigo"]);
    expect(eff.tables.find((t) => t.name === "login")!.foreign_keys[0]).toMatchObject({ references_table: "iam.membro", references_columns: ["codigo"] });
  });
});

describe("alterações não salvas na Gestão", () => {
  it("trocar de aba ou sair pelo menu pergunta antes; recusar mantém a tela e o rascunho", async () => {
    const jean = { ...BIA, can_manage_users: true };
    const user = { ...ANA, cargo: "dev", is_bootstrap: false };
    fakeApi([{ path: "/me", body: jean }, { path: "/auth/dev-users", body: DEV_USERS }, { path: "/cargos", body: { items: [] } },
      { path: /^\/users/, body: { items: [user], total: 1, page: 1, per_page: 8 } }, { path: /^\/requests/, body: { items: [] } }]);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    renderAt("/gestao");
    await userEvent.click(await screen.findByRole("switch", { name: "Fechar versão — dev-ana" }));
    await userEvent.click(screen.getByRole("tab", { name: "Cargos" }));
    await userEvent.click(screen.getByRole("link", { name: "Versões" }));
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(screen.getByText("1 alteração não salva")).toBeInTheDocument();
    confirm.mockReturnValue(true);
    await userEvent.click(screen.getByRole("link", { name: "Requisições" }));
    expect(await screen.findByRole("heading", { name: "Requisições" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("link", { name: "Versões" }));   // nada pendente: não pergunta mais
    expect(confirm).toHaveBeenCalledTimes(3);
  });
});

describe("muito volume", () => {
  it("a paginação mostra só as pontas e as vizinhas", () => {
    expect(pageNumbers(1, 7)).toEqual([1, 2, 3, 4, 5, 6, 7]);
    expect(pageNumbers(1, 51)).toEqual([1, 2, 3, 4, 5, null, 51]);
    expect(pageNumbers(26, 51)).toEqual([1, null, 25, 26, 27, null, 51]);
    expect(pageNumbers(51, 51)).toEqual([1, null, 47, 48, 49, 50, 51]);
  });

  it("a fila com 354 requisições tem poucos botões e busca", async () => {
    const items = Array.from({ length: 354 }, (_, i) => ({ request: request({ id: i + 1, title: `Carga ${i + 1}` }),
      migration: { ...detail().migrations[0], id: i + 1, request_id: i + 1 } }));
    fakeApi([{ path: "/me", body: BIA }, { path: "/auth/dev-users", body: DEV_USERS }, { path: "/drift-fixes", body: { items: [] } },
      { path: /^\/review-queue/, body: { items, next_cursor: null } }, { path: /^\/requests\/\d+/, body: detail() }]);
    renderAt("/review");
    const pager = await screen.findByRole("navigation", { name: "Paginação" });
    expect(within(pager).getAllByRole("button")).toHaveLength(8);
    await userEvent.click(within(pager).getByRole("button", { name: "51" }));
    expect(screen.getByText("351–354 de 354")).toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar na fila" }), "#200");
    expect(screen.getByText("Aguardando decisão · 1 de 354")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /#200 Carga 200/ })).toBeInTheDocument();
  });
});
