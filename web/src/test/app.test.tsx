import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ANA, BIA, checkRun, detail, DEV_USERS, fakeApi, NOW, request, SCHEMA_ROUTE, VIEWER } from "./fakeApi";
import type { CheckRun } from "../types";
import { hold } from "./hold";
import { renderAt } from "./render";

const base = (me: unknown, mode: "dev" | "github" = "dev") => [
  { path: "/me", body: me, status: me ? 200 : 401 },
  { path: "/auth/config", body: { mode, org: mode === "github" ? "org-x" : null } },
  { path: "/auth/dev-users", body: DEV_USERS },
];

describe("login e troca de usuário", () => {
  it("sem sessão mostra o login só com o GitHub (modo github)", async () => {
    fakeApi(base(null, "github"));
    renderAt("/requests/7");
    expect(await screen.findByRole("heading", { name: "Hub de migrations" })).toBeInTheDocument();
    expect(screen.getByText("Pedir, checar, aprovar e aplicar migrations.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Entrar com GitHub" })).toHaveAttribute("href", "/api/v1/auth/github/login");
    expect(screen.getByText(/Sem acesso\?/)).toHaveTextContent("Sem acesso? Fale com um DBA");
    expect(screen.queryByRole("combobox", { name: "Trocar de usuário" })).not.toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();   // sem usuário e senha
  });

  it("no modo dev o login também tem o seletor de usuário", async () => {
    fakeApi(base(null));
    renderAt("/requests");
    await screen.findByRole("link", { name: "Entrar com GitHub" });
    const select = await screen.findByRole("combobox", { name: "Trocar de usuário" });
    expect(await within(select).findByText(/dba-bia/)).toBeInTheDocument();
  });

  it("mostra o motivo quando o GitHub recusou o login", async () => {
    fakeApi(base(null, "github"));
    renderAt("/login?erro=fora_da_org");
    expect(await screen.findByRole("alert")).toHaveTextContent("não é membro da organização");
  });

  it("sessão aberta de quem foi desativado volta para o login com o motivo", async () => {
    fakeApi([{ path: "/me", status: 403, body: { title: "Sem permissão", status: 403, detail: "Seu acesso ao hub está desativado. Fale com um DBA." } },
      { path: "/auth/config", body: { mode: "github", org: "org-x" } }]);
    renderAt("/requests/7");
    expect(await screen.findByRole("alert")).toHaveTextContent("Seu acesso ao hub está desativado");
    expect(screen.getByRole("link", { name: "Entrar com GitHub" })).toBeInTheDocument();
  });

  it("perder o acesso no meio do uso (saiu da org) leva ao login com o motivo", async () => {
    const out = { title: "Sem permissão", status: 403, detail: "Sua conta do GitHub não é mais membro da organização org-x. Peça acesso a um DBA." };
    let gone = false;
    fakeApi([
      { path: "/auth/config", body: { mode: "github", org: "org-x" } },
      { path: /^\/requests/, body: { items: [], next_cursor: null } },
    ]);
    const fetchSpy = vi.mocked(globalThis.fetch);
    const original = fetchSpy.getMockImplementation()!;
    fetchSpy.mockImplementation(async (input, init) => {
      const path = new URL(String(input), "http://localhost").pathname.replace("/api/v1", "");
      if (path === "/me") return new Response(JSON.stringify(gone ? out : ANA), { status: gone ? 403 : 200 });
      if (gone) return new Response(JSON.stringify(out), { status: 403 });
      return original(input, init);
    });
    renderAt("/requests");
    await screen.findByRole("heading", { name: "Requisições" });
    gone = true;
    await userEvent.click(screen.getByRole("checkbox", { name: "Só as minhas" }));   // próxima chamada dá 403
    expect(await screen.findByRole("alert")).toHaveTextContent("não é mais membro da organização org-x");
  });

  it("leitor vê o aviso e não tem como criar requisição", async () => {
    fakeApi([...base(VIEWER, "github"), { path: /^\/requests/, body: { items: [], next_cursor: null } }]);
    renderAt("/requests/new");
    expect(await screen.findByRole("heading", { name: "Requisições" })).toBeInTheDocument();   // /requests/new volta para a lista
    expect(screen.getByRole("note")).toHaveTextContent("acesso só de leitura");
    expect(screen.queryByRole("link", { name: "Nova" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Nova requisição" })).not.toBeInTheDocument();
  });

  it("sem o usuário inicial, /auth/bootstrap volta com o motivo", async () => {
    fakeApi(base(null, "github"));
    renderAt("/login?erro=inicial");
    expect(await screen.findByRole("alert")).toHaveTextContent("O usuário inicial não existe mais");
  });

  it("logado, /login volta para o início", async () => {
    fakeApi([...base(ANA, "github"), { path: /^\/requests/, body: { items: [] } }]);
    renderAt("/login");
    expect(await screen.findByRole("heading", { name: "Início" })).toBeInTheDocument();
  });

  it("no modo github o topo não tem seletor de usuário", async () => {
    fakeApi([...base(ANA, "github"), { path: /^\/requests/, body: { items: [] } }]);
    renderAt("/requests");
    await screen.findByRole("heading", { name: "Requisições" });
    expect(screen.getByRole("img", { name: "Data Team" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox", { name: "Trocar de usuário" })).not.toBeInTheDocument();
  });

  it("no modo github, quem tem can_impersonate vê o seletor e entra como outra pessoa", async () => {
    const calls = fakeApi([...base({ ...BIA, can_impersonate: true }, "github"), { path: /^\/requests/, body: { items: [] } },
      { path: "/auth/impersonate/users", body: DEV_USERS },
      { method: "POST", path: "/auth/impersonate", status: 204 }]);
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    renderAt("/requests");
    const select = await screen.findByRole("combobox", { name: "Trocar de usuário" });
    await within(select).findByText(/dev-ana/);
    await userEvent.selectOptions(select, "1001");
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/"));
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({ github_id: 1001 });
  });

  it("como outra pessoa, mostra a faixa e volta", async () => {
    const calls = fakeApi([...base({ ...ANA, can_impersonate: true, impersonated_by: "dba-bia" }, "github"),
      { path: /^\/requests/, body: { items: [] } }, { path: "/auth/impersonate/users", body: DEV_USERS },
      { method: "POST", path: "/auth/impersonate/stop", status: 204 }]);
    const assign = vi.fn();
    vi.spyOn(window, "location", "get").mockReturnValue({ ...window.location, assign } as Location);
    renderAt("/requests");
    expect(await screen.findByRole("status")).toHaveTextContent("Você está como dev-ana (dev)");
    await userEvent.click(screen.getByRole("button", { name: "Voltar para dba-bia" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("/"));
    expect(calls.some((c) => c.method === "POST" && c.path === "/auth/impersonate/stop")).toBe(true);
  });

  it("o botão de tema alterna Sistema, Claro e Escuro e salva a escolha", async () => {
    fakeApi(base(null, "github"));
    renderAt("/requests");
    const btn = await screen.findByRole("button", { name: /^Tema: Sistema/ });
    await userEvent.click(btn);
    expect(document.documentElement).toHaveAttribute("data-theme", "light");
    await userEvent.click(screen.getByRole("button", { name: /^Tema: Claro/ }));
    expect(document.documentElement).toHaveAttribute("data-theme", "dark");
    expect(localStorage.getItem("hub-theme")).toBe("dark");
    await userEvent.click(screen.getByRole("button", { name: /^Tema: Escuro/ }));
    expect(document.documentElement).not.toHaveAttribute("data-theme");
    expect(localStorage.getItem("hub-theme")).toBeNull();
  });

  it("o menu do DBA só aparece para DBA", async () => {
    fakeApi([...base(ANA), { path: /^\/requests/, body: { items: [] } }]);
    renderAt("/requests");
    await screen.findByRole("heading", { name: "Requisições" });
    expect(screen.queryByRole("link", { name: "Fila do DBA" })).not.toBeInTheDocument();
  });
});

describe("lista de requisições", () => {
  it("mostra as requisições e filtra por status e minhas", async () => {
    const calls = fakeApi([...base(ANA), { path: /^\/requests/, body: { items: [request()], next_cursor: null } }]);
    renderAt("/requests");
    expect(await screen.findByRole("link", { name: "Adicionar email em member" })).toHaveAttribute("href", "/requests/7");
    expect(within(screen.getByRole("table")).getByText("aguardando DBA")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Filtrar por status" }), "approved");
    await userEvent.click(screen.getByRole("checkbox", { name: "Só as minhas" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/requests?status=approved&mine=true&limit=20")).toBe(true));
  });
});

describe("nova requisição", () => {
  it("envia o modo guiado e vai para o detalhe", async () => {
    const calls = fakeApi([...base(ANA), SCHEMA_ROUTE,
      { method: "POST", path: "/requests", status: 201, body: detail({ status: "awaiting_publish" }) },
      { path: "/requests/7", body: detail({ status: "awaiting_publish" }) }]);
    renderAt("/requests/new");
    await userEvent.type(await screen.findByLabelText("Título"), "Adicionar email");
    const browser = await screen.findByRole("region", { name: "Schema do escopo" });
    await userEvent.click(within(browser).getByRole("button", { name: "iam ›" }));
    await userEvent.click(within(browser).getByRole("button", { name: "member" }));
    await userEvent.click(within(browser).getByRole("button", { name: "+ Coluna" }));
    await userEvent.type(within(browser).getByLabelText("Nome da coluna"), "email");
    await userEvent.selectOptions(within(browser).getByLabelText("Tipo da coluna"), "varchar");
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    await screen.findByRole("heading", { name: /#7/ });
    const post = calls.find((c) => c.method === "POST" && c.path === "/requests")!;
    expect(post.body).toEqual({
      title: "Adicionar email", scope: "whitelabel", mode: "guided",
      input: { operations: [{ type: "add_column", table: "iam.member",
        column: { name: "email", data_type: "varchar(255)", nullable: true, default: null, primary_key: false } }] },
    });
  });

  it("modo SQL e erro da API aparecem no formulário", async () => {
    fakeApi([...base(ANA), { method: "POST", path: "/requests", status: 400,
      body: { title: "Requisição inválida", status: 400, detail: "Campo faltando ou inválido.",
        errors: [{ field: "title", message: "O título precisa ter letras ou números." }] } }]);
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    await userEvent.type(screen.getByLabelText("Título"), ".");
    await userEvent.type(screen.getByRole("textbox", { name: "SQL" }), "CREATE TABLE public.t (id int);");
    await userEvent.click(screen.getByRole("tab", { name: /^Rollback/ }));
    await userEvent.type(screen.getByLabelText(/Rollback/), "DROP TABLE public.t;");
    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("title: O título precisa ter letras ou números.");
  });
});

describe("detalhe da requisição", () => {
  it("mostra arquivo, passos do check e quem disparou", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: detail({
      migrations: [{ ...detail().migrations[0], check_runs: [checkRun({ id: 9, requested_by: { id: 2, github_login: "dba-bia" } }), checkRun()] }],
    }) }]);
    renderAt("/requests/7");
    expect(await screen.findByText(/rodado por dba-bia/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("tab", { name: "Arquivo gerado" }));
    expect(screen.getByText("changelogs/whitelabel-dev/r7_adicionar-email-em-member.yaml")).toBeInTheDocument();
    expect(screen.getByText(/automático/)).toBeInTheDocument();
    expect(screen.getAllByText("preparar").length).toBeGreaterThan(0);
  });

  it("a aba Rollback mostra o SQL que desfaz, guardado pelo check", async () => {
    const run = checkRun({ result: { ...checkRun().result, rollback_sql: "ALTER TABLE iam.member DROP COLUMN email;" } as unknown as CheckRun["result"] });
    fakeApi([...base(ANA), { path: "/requests/7", body: detail({ migrations: [{ ...detail().migrations[0], check_runs: [run] }] }) }]);
    renderAt("/requests/7");
    await userEvent.click(await screen.findByRole("tab", { name: "Rollback" }));
    expect(screen.getByRole("tabpanel")).toHaveTextContent("ALTER TABLE iam.member DROP COLUMN email;");
  });

  it("quem pediu corrige com PATCH; outra pessoa não vê o botão", async () => {
    const calls = fakeApi([...base(ANA), { path: "/requests/7", body: detail({ status: "rejected" }) },
      { method: "PATCH", path: "/requests/7", body: detail({ status: "awaiting_publish" }) }]);
    renderAt("/requests/7");
    await userEvent.click(await screen.findByRole("link", { name: "Corrigir" }));
    const title = await screen.findByLabelText("Título");
    await userEvent.clear(title);
    await userEvent.type(title, "Adicionar email (corrigido)");
    await userEvent.click(screen.getByRole("button", { name: "Salvar correção" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toMatchObject({ title: "Adicionar email (corrigido)", scope: "whitelabel" });
  });

  it("DBA vê decisão e rodar checks; motivo é obrigatório", async () => {
    const calls = fakeApi([...base(BIA), { path: "/requests/7", body: detail() },
      { method: "POST", path: "/migrations/5/check-runs", status: 202, body: checkRun({ status: "queued" }) },
      { method: "POST", path: "/migrations/5/decisions", status: 201, body: {} }]);
    renderAt("/requests/7");
    const approve = await screen.findByRole("button", { name: "Segure para aprovar" });
    expect(approve).toBeDisabled();
    expect(approve).not.toHaveClass("danger");
    expect(screen.queryByRole("button", { name: "Corrigir" })).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Motivo da decisão"), "Revisado, ok");
    await userEvent.click(approve);
    expect(calls.some((c) => c.path === "/migrations/5/decisions")).toBe(false);   // clicar não basta
    await hold(approve);
    await waitFor(() => expect(calls.find((c) => c.path === "/migrations/5/decisions")?.body)
      .toEqual({ decision: "approved", reason: "Revisado, ok", acknowledge_irreversible: false }));
    await userEvent.click(screen.getByRole("button", { name: "Rodar checks" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/migrations/5/check-runs")).toBe(true));
    expect(screen.queryByText(/colocado na fila/)).not.toBeInTheDocument();
  });

  it("consulta de novo enquanto está em checks", async () => {
    const calls = fakeApi([...base(ANA), { path: "/requests/7", body: detail({ status: "awaiting_checks" }) }]);
    renderAt("/requests/7");
    await screen.findByText(/Atualizando sozinho/);
    await waitFor(() => expect(calls.filter((c) => c.path === "/requests/7").length).toBeGreaterThan(1), { timeout: 3000 });
  });
});

describe("fila do DBA", () => {
  const warning = { rule: "irreversible", level: "warning" as const, message: "apaga dados", statement: "ALTER TABLE iam.member DROP COLUMN name" };

  it("lista à esquerda e o resumo da escolhida à direita, com SQL, checks e o caminho para decidir", async () => {
    const mig = { ...detail().migrations[0], warnings: [warning] };
    const other = { request: request({ id: 8, title: "Índice em fin.feng_antifraud", scope: "feng" }),
      migration: { ...detail().migrations[0], id: 6, warnings: [], generated_sql: "CREATE INDEX ix ON fin.feng_antifraud (id);" } };
    fakeApi([...base(BIA), { path: /^\/review-queue/, body: { items: [{ request: request(), migration: mig }, other] } },
      { path: "/requests/7", body: detail({ migrations: [mig] }) },
      { path: "/requests/8", body: detail({ id: 8, migrations: [{ ...other.migration, check_runs: [] }] }) }]);
    renderAt("/review");
    const list = await screen.findByRole("navigation", { name: "Requisições aguardando decisão" });
    expect(within(list).getAllByRole("button").map((b) => b.getAttribute("aria-pressed"))).toEqual(["true", "false"]);
    expect(within(list).getByText("irreversível")).toBeInTheDocument();
    const preview = screen.getByRole("region", { name: "Resumo da requisição 7" });
    expect(within(preview).getByRole("link", { name: "Abrir para decidir" })).toHaveAttribute("href", "/requests/7");
    expect(within(preview).getByText("Operação irreversível")).toBeInTheDocument();
    expect(await within(preview).findByText("preparar")).toBeInTheDocument();
    expect(screen.queryByLabelText("Motivo da decisão")).not.toBeInTheDocument();   // a decisão é no detalhe

    await userEvent.click(within(list).getByRole("button", { name: /#8 Índice em fin.feng_antifraud/ }));
    const second = screen.getByRole("region", { name: "Resumo da requisição 8" });
    expect(within(second).getByRole("link", { name: "Abrir para decidir" })).toHaveAttribute("href", "/requests/8");
    expect(second).toHaveTextContent("CREATE INDEX ix ON fin.feng_antifraud");
  });

  it("requisição feita por IA mostra o card no resumo; a feita pela tela não", async () => {
    const m = detail().migrations[0];
    const ai = { request: request({ id: 7, created_via: "mcp" }), migration: m };
    const web = { request: request({ id: 8, title: "Feita na tela" }), migration: { ...m, id: 6 } };
    fakeApi([...base(BIA), { path: /^\/review-queue/, body: { items: [ai, web] } },
      { path: "/requests/7", body: detail({ migrations: [m] }) }, { path: "/requests/8", body: detail({ id: 8, migrations: [] }) }]);
    renderAt("/review");
    const first = await screen.findByRole("region", { name: "Resumo da requisição 7" });
    expect(within(first).getByText("Feita por IA")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /#8 Feita na tela/ }));
    expect(within(screen.getByRole("region", { name: "Resumo da requisição 8" })).queryByText("Feita por IA")).not.toBeInTheDocument();
  });

  it("pagina a lista (7 por página) e junta as páginas da API pelo cursor", async () => {
    const m = detail().migrations[0];
    const mk = (id: number) => ({ request: request({ id, title: `Req ${id}` }), migration: { ...m, id: 100 + id } });
    const calls = fakeApi([...base(BIA),
      { path: "/review-queue?limit=50", body: { items: Array.from({ length: 6 }, (_, i) => mk(i + 1)), next_cursor: "abc" } },
      { path: "/review-queue?cursor=abc&limit=50", body: { items: Array.from({ length: 5 }, (_, i) => mk(i + 7)), next_cursor: null } },
      { path: /^\/requests\/\d+$/, body: detail({ migrations: [] }) }]);
    renderAt("/review");
    const list = await screen.findByRole("navigation", { name: "Requisições aguardando decisão" });
    expect(calls.filter((c) => c.path.startsWith("/review-queue"))).toHaveLength(2);
    expect(within(list).getByText("Aguardando decisão · 11")).toBeInTheDocument();
    expect(within(list).getAllByRole("button", { name: /^#\d+ Req/ })).toHaveLength(7);
    expect(within(list).getByText("1–7 de 11")).toBeInTheDocument();
    expect(within(list).getByRole("button", { name: "Anterior" })).toBeDisabled();

    await userEvent.click(within(list).getByRole("button", { name: "Próxima" }));
    expect(within(list).getAllByRole("button", { name: /^#\d+ Req/ })).toHaveLength(4);
    expect(within(list).getByText("8–11 de 11")).toBeInTheDocument();
    expect(within(list).getByRole("button", { name: "Próxima" })).toBeDisabled();
    expect(await screen.findByRole("region", { name: "Resumo da requisição 8" })).toBeInTheDocument();   // seleciona a 1ª da página
    await userEvent.click(within(list).getByRole("button", { name: "Anterior" }));
    expect(within(list).getByRole("button", { name: /^#1 Req 1/ })).toBeInTheDocument();
  });

  it("com até 7 requisições não mostra paginação", async () => {
    const m = detail().migrations[0];
    fakeApi([...base(BIA), { path: /^\/review-queue/, body: { items: [{ request: request(), migration: m }] } },
      { path: "/requests/7", body: detail({ migrations: [m] }) }]);
    renderAt("/review");
    await screen.findByRole("navigation", { name: "Requisições aguardando decisão" });
    expect(screen.queryByRole("group", { name: "Paginação" })).not.toBeInTheDocument();
  });

  it("irreversível: aprovar fica vermelho e só libera depois da confirmação", async () => {
    const mig = { ...detail().migrations[0], warnings: [warning] };
    const calls = fakeApi([...base(BIA), { path: "/requests/7", body: detail({ migrations: [mig] }) },
      { method: "POST", path: "/migrations/5/decisions", status: 201, body: {} }]);
    renderAt("/requests/7");
    const approve = await screen.findByRole("button", { name: "Segure para aprovar" });
    expect(approve).toHaveClass("danger");
    await userEvent.type(screen.getByLabelText("Motivo da decisão"), "ok");
    expect(approve).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /operação irreversível/ }));
    expect(approve).toBeEnabled();
    await hold(approve);
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ acknowledge_irreversible: true }));
  });

  it("dev não vê a fila", async () => {
    fakeApi(base(ANA));
    renderAt("/review");
    expect(await screen.findByText(/só para DBA/)).toBeInTheDocument();
  });
});

describe("entrar na versão", () => {
  it.each([
    ["https://github.com/Org/changelogs/pull/1", 1],
    ["local:migration/7-a", 0],
  ])("Ver PR só aparece com o repositório no GitHub (%s)", async (pr_url, links) => {
    fakeApi([...base(ANA), { path: "/requests/7", body: detail({ migrations: [{ ...detail().migrations[0], pr_url }] }) }]);
    renderAt("/requests/7");
    await screen.findByRole("heading", { name: /#7/ });
    const found = screen.queryAllByRole("link", { name: "Ver PR" });
    expect(found).toHaveLength(links);
    if (links) expect(found[0]).toHaveAttribute("href", pr_url);
  });

  it("DBA põe na versão uma aprovada de antes e vê a versão", async () => {
    const merged = detail({ status: "merged", migrations: [{ ...detail().migrations[0], version_number: 7, merge_commit_sha: "b".repeat(40),
      merged_at: "2026-11-29T18:47:00Z", release_id: 3, release_label: "1.3", release_closed_at: "2026-11-29T18:47:00Z" }] });
    const calls = fakeApi([...base(BIA), { path: "/requests/7", body: detail({ status: "approved" }) },
      { method: "POST", path: "/requests/7/merge", body: merged }]);
    renderAt("/requests/7");
    await hold(await screen.findByRole("button", { name: "Segure para pôr na versão" }));
    expect(await screen.findByText(/Mergeada na/, { selector: ".alert" })).toHaveTextContent("Mergeada na versão 1.3");
    expect(calls.some((c) => c.method === "POST" && c.path === "/requests/7/merge")).toBe(true);
  });

  it("dev não vê o botão de pôr na versão", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: detail({ status: "approved" }) }]);
    renderAt("/requests/7");
    await screen.findByRole("heading", { name: /#7/ });
    expect(screen.queryByRole("button", { name: "Segure para pôr na versão" })).not.toBeInTheDocument();
  });

  it("com o check desatualizado, avisa e trava o aprovar", async () => {
    fakeApi([...base(BIA), { path: "/requests/7", body: detail({ migrations: [{ ...detail().migrations[0], check_outdated: true }] }) }]);
    renderAt("/requests/7");
    expect(await screen.findByText(/Check desatualizado/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Motivo da decisão"), "ok");
    expect(screen.getByRole("button", { name: "Segure para aprovar" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reprovar" })).toBeEnabled();
  });
});

describe("quatro olhos na tela", () => {
  it("DBA na própria requisição: aprovar travado com o motivo, reprovar liberado", async () => {
    fakeApi([...base(BIA), { path: "/requests/7", body: detail({ requester: { id: 2, github_login: "dba-bia", name: "Bia" } }) }]);
    renderAt("/requests/7");
    const approve = await screen.findByRole("button", { name: "Segure para aprovar" });
    await userEvent.type(screen.getByLabelText("Motivo da decisão"), "desisto");
    expect(approve).toBeDisabled();
    expect(screen.getByText(/Você não pode aprovar sua própria requisição/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reprovar" })).toBeEnabled();
  });
});

describe("rodar checks depois do merge", () => {
  it("não aparece numa requisição já mergeada", async () => {
    // numa versão ainda aberta: sem número, mas já está na main
    const merged = detail({ status: "merged", jira: { key: "DB-290", summary: "x" }, migrations: [{ ...detail().migrations[0],
      merge_commit_sha: "b".repeat(40), merged_at: "2026-11-29T18:47:00Z", release_id: 3 }] });
    fakeApi([...base(BIA), { path: "/requests/7", body: merged }, { path: /^\/jira/, body: {} }]);
    renderAt("/requests/7");
    expect(await screen.findByText(/Mergeada na/, { selector: ".alert" })).toHaveTextContent("Mergeada na versão aberta da DB-290");
    expect(screen.queryByRole("button", { name: "Rodar checks" })).not.toBeInTheDocument();
  });
});

describe("linha do tempo e passos e log", () => {
  const steps = (lintStatus: "passed" | "failed", extra = {}) => ({
    steps: [{ name: "preparar", status: "passed", seconds: 1, detail: null },
      { name: "lint", status: lintStatus, seconds: 0, detail: lintStatus === "failed" ? "NOT NULL sem default" : null },
      { name: "aplicar", status: lintStatus === "failed" ? "passed" : "passed", seconds: 1, detail: null }],
    generated_sql: "ALTER TABLE iam.member ADD x int;", ...extra,
  }) as never;
  const LOG = "### baseline: teste-dev.dump\n### preparar: update --label-filter=whitelabel (exit 0, 1.0s)\nUPDATE SUMMARY\n"
    + "### lint: squawk --reporter json + regra irreversible (1 achado(s), 0.02s)\n[warning] renaming-column: renomear quebra o app\n";
  const w = { rule: "renaming-column", level: "warning" as const, message: "renomear quebra o app", statement: "ALTER TABLE x" };

  const twoCommits = () => {
    const base = detail().migrations[0];
    const old = { ...base, id: 4, is_latest_commit: false, commit_sha: "c".repeat(40), created_at: "2026-11-28T10:00:00Z",
      check_runs: [checkRun({ id: 2, migration_id: 4, status: "failed", created_at: "2026-11-28T10:01:00Z", result: steps("failed") })],
      decisions: [{ id: 1, migration_id: 4, decision: "rejected" as const, origin: "automatic" as const, user: null, check_run_id: 2,
        reason: "Checks reprovaram. lint: NOT NULL sem default\nlinha 2 do motivo", created_at: "2026-11-28T10:02:00Z" }] };
    const cur = { ...base, created_at: "2026-11-28T11:00:00Z",
      check_runs: [checkRun({ id: 3, created_at: "2026-11-28T11:01:00Z", log: LOG, result: steps("passed", { lint: [w], warnings: [w], baseline: "teste-dev.dump" }) })],
      decisions: [{ id: 2, migration_id: 5, decision: "approved" as const, origin: "dba" as const, user: { id: 2, github_login: "dba-bia" },
        check_run_id: null, reason: "ok", created_at: "2026-11-28T11:05:00Z" }] };
    return detail({ created_at: "2026-11-28T09:59:00Z", status: "approved", migrations: [cur, old] });
  };

  it("conta a história do mais recente para o mais antigo", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: twoCommits() }]);
    renderAt("/requests/7");
    const tl = await screen.findByRole("region", { name: "Linha do tempo" });
    const items = within(tl).getAllByRole("listitem").map((li) => li.textContent ?? "");
    expect(items.map((t) => t.match(/^(Aprovada|Check #3|Commit|Reprovada|Check #2|Criada)/)?.[0])).toEqual(
      ["Aprovada", "Check #3", "Commit", "Reprovada", "Check #2", "Commit", "Criada"]);
    expect(within(tl).getAllByText(/automático/)).toHaveLength(2);
  });

  it("o check escolhido vale para passos e log: baseline, lint aberto com o Squawk, passos fechados", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: twoCommits() }]);
    renderAt("/requests/7");
    const box = await screen.findByRole("region", { name: "Passos e log" });
    expect(within(box).getByText(/teste-dev\.dump/)).toBeInTheDocument();
    // recolhido por padrão, com o resumo na barra
    const panel = box.querySelector("details.steps-panel")!;
    expect(panel).not.toHaveAttribute("open");
    expect(panel.querySelector("summary")).toHaveTextContent(/Passos e log/);
    const [prep, lint] = box.querySelectorAll(".steps-log details");
    expect(prep).not.toHaveAttribute("open");
    expect(lint).toHaveAttribute("open");
    expect(lint.querySelector(".cell-mark")).toHaveTextContent("!");
    expect(within(lint as HTMLElement).getByText(/renaming-column: renomear quebra o app/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Check #3" })).toHaveAttribute("aria-pressed", "true");
  });

  it("clicar noutro check troca os passos; o passo que falhou abre com o detalhe", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: twoCommits() }]);
    renderAt("/requests/7");
    await userEvent.click(await screen.findByRole("button", { name: "Check #2" }));
    const box = screen.getByRole("region", { name: "Passos e log" });
    expect(within(box).getByText(/check #2/)).toBeInTheDocument();
    const lint = box.querySelectorAll(".steps-log details")[1];
    expect(box.querySelector("summary")).toHaveTextContent(/falhou/);
    expect(lint).toHaveAttribute("open");
    expect(lint.querySelector(".cell-mark")).toHaveTextContent("✗");
    expect(within(lint as HTMLElement).getByText("NOT NULL sem default")).toBeInTheDocument();
  });

  it("um banco: a saída de cada passo aparece mesmo com o log por banco", async () => {
    const log = "## banco local:dev (baseline baselines/local-dev.sql@f3775f8)\n### baseline: baselines/local-dev.sql@f3775f8\n"
      + "### preparar: update --label-filter=whitelabel-dev or local-dev (exit 0, 1.1s)\nUPDATE SUMMARY local\n";
    const one = detail(); const m = one.migrations[0];
    m.check_runs = [checkRun({ log, result: { steps: [{ name: "preparar", status: "passed", seconds: 1.1, detail: null, scope: "local:dev" }],
      databases: [{ scope: "local:dev", status: "succeeded", baseline: "baselines/local-dev.sql@f3775f8" }],
      baseline: "baselines/local-dev.sql@f3775f8" } as never })];
    fakeApi([...base(ANA), { path: "/requests/7", body: one }]);
    renderAt("/requests/7");
    const box = await screen.findByRole("region", { name: "Passos e log" });
    expect(within(box).getByText("UPDATE SUMMARY local")).toBeInTheDocument();
    expect(within(box).queryByText("Sem saída registrada.")).not.toBeInTheDocument();
    expect(within(box).queryByRole("tablist")).not.toBeInTheDocument();
  });

  it("rodada em vários bancos: um card com o resumo; expandir mostra um check por banco", async () => {
    const st = (name: string, status: string) => ({ name, status, seconds: 1, detail: status === "failed" ? `falhou em ${name}` : null });
    const run = (id: number, scope: string, status: string, steps: object[]) =>
      checkRun({ id, batch: 20, scope, status: status as never, finished_at: status === "running" ? null : NOW,
        log: `### aplicar: update (exit 0, 1s)\nsaida de ${scope}\n`, result: { steps } as never });
    const multi = detail({ scope: "whitelabel", status: "checking" }); const m = multi.migrations[0];
    m.check_runs = [run(23, "c:dev", "queued", []), run(22, "b:dev", "failed", [st("preparar", "passed"), st("aplicar", "failed")]),
      run(21, "a:dev", "succeeded", [st("preparar", "passed"), st("aplicar", "passed")])];
    fakeApi([...base(ANA), { path: "/requests/7", body: multi }]);
    renderAt("/requests/7");
    const tl = await screen.findByRole("region", { name: "Linha do tempo" });
    const card = within(tl).getByRole("button", { name: "Checks #21–23" });
    expect(card).toHaveTextContent("3 bancos de dev");
    expect(card).toHaveTextContent("1/3 passaram");
    expect(card.querySelectorAll(".seg")).toHaveLength(4);
    // abre no banco que reprovou
    const box = screen.getByRole("region", { name: "Passos e log" });
    expect(within(box).getByText(/check #22/)).toBeInTheDocument();
    expect(within(box).getByText("b:dev")).toBeInTheDocument();
    expect(within(box).getByText("falhou em aplicar")).toBeInTheDocument();

    expect(within(tl).queryByRole("button", { name: "Check #21" })).not.toBeInTheDocument();
    await userEvent.click(within(tl).getByRole("button", { name: /ver por banco/ }));
    expect(within(tl).getByRole("button", { name: "Check #23" })).toHaveTextContent(/^…c/);   // só o cliente: todos são de dev
    await userEvent.click(within(tl).getByRole("button", { name: "Check #21" }));
    expect(within(box).getByText(/check #21/)).toBeInTheDocument();
    expect(within(box).getByText("saida de a:dev")).toBeInTheDocument();
    await userEvent.click(within(tl).getByRole("button", { name: "Check #23" }));
    expect(within(box).getByText("Na fila: o runner ainda não pegou este check.")).toBeInTheDocument();
  });

  it("a barrinha do check tem uma cor por passo", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: twoCommits() }]);
    renderAt("/requests/7");
    const card = await screen.findByRole("button", { name: "Check #2" });
    expect([...card.querySelectorAll(".seg")].map((s) => s.className)).toEqual(["seg ok", "seg bad", "seg ok"]);
    expect([...screen.getByRole("button", { name: "Check #3" }).querySelectorAll(".seg")].map((s) => s.className))
      .toEqual(["seg ok", "seg warn", "seg ok"]);
  });

  it("rodando, a barrinha enche com o andamento e mostra o que falta", async () => {
    const d = detail({ status: "checking" });
    d.migrations[0].check_runs = [checkRun({ id: 9, status: "running", finished_at: null, result: null,
      progress: [{ name: "preparar", status: "passed", seconds: 1 }, { name: "dry-run", status: "passed", seconds: 1 }] })];
    fakeApi([...base(ANA), { path: "/requests/7", body: d }]);
    renderAt("/requests/7");
    const card = await screen.findByRole("button", { name: "Check #9" });
    expect([...card.querySelectorAll(".seg")].map((s) => s.className)).toEqual(["seg ok", "seg ok", "seg na", "seg na", "seg na", "seg na"]);
  });

  it("com check na fila ou rodando, Rodar checks trava e mostra o andamento", async () => {
    const at = (status: "queued" | "running" | "succeeded") => {
      const d = detail(); d.migrations[0].check_runs = [checkRun({ id: 9, status, result: null })];
      return d;
    };
    for (const [status, name] of [["queued", "Na fila…"], ["running", "Rodando checks…"]] as const) {
      fakeApi([...base(BIA), { path: "/requests/7", body: at(status) }]);
      const { unmount } = renderAt("/requests/7");
      expect(await screen.findByRole("button", { name })).toBeDisabled();
      expect(screen.queryByRole("button", { name: "Rodar checks" })).not.toBeInTheDocument();
      unmount();
    }
    fakeApi([...base(BIA), { path: "/requests/7", body: at("succeeded") }]);
    renderAt("/requests/7");
    expect(await screen.findByRole("button", { name: "Rodar checks" })).toBeEnabled();
  });

  it("check na fila avisa nos passos", async () => {
    fakeApi([...base(ANA), { path: "/requests/7", body: detail({ status: "awaiting_checks", migrations: [{ ...detail().migrations[0],
      check_runs: [checkRun({ status: "queued", result: null, log: null, finished_at: null })] }] }) }]);
    renderAt("/requests/7");
    expect(await screen.findByText(/Na fila: o runner ainda não pegou este check/)).toBeInTheDocument();
  });
});

