import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { updatedAgo } from "../components/jira/JiraBits";
import { refFrom } from "../components/jira/JiraField";
import { ANA, BIA, detail, DEV_USERS, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const BASE = "https://feng.atlassian.net";
const NOW_ISO = "2026-12-10T10:00:00.000-0300";
const ICON = "/rest/api/2/universal_avatar/view/type/issuetype/avatar/10322?size=medium";
const STATUS = { configured: true, required: true, base_url: BASE, can_connect: true, can_paste: false, connected: true,
  account: { name: "Ana", email: "ana@feng.com", linked_at: "2026-12-10T12:00:00Z" } };
const ON = { path: "/jira", body: STATUS };
const ISSUE = { key: "DB-312", summary: "Telefone de alerta no Power BI", type: "Tarefa", type_icon: ICON,
  status: "Em progresso", status_category: "indeterminate", project: "[Tech] Database Team", project_key: "DB",
  updated: "2026-11-26T12:00:00Z", url: `${BASE}/browse/DB-312` };
const OTHER = { ...ISSUE, key: "FLA-11702", summary: "Alerta por telefone", status: "Backlog", status_category: "new",
  project: "Flamengo", project_key: "FLA", url: `${BASE}/browse/FLA-11702` };
const cob = (n: number) => ({ ...ISSUE, key: `COB-${n}`, summary: `COB NEWS #${n}`, project: "COB", project_key: "COB",
  url: `${BASE}/browse/COB-${n}` });
const base = (me = ANA) => [{ path: "/me", body: me }, { path: "/auth/dev-users", body: DEV_USERS }];
const searches = (calls: { path: string }[]) => calls.filter((c) => c.path.startsWith("/jira/issues")).map((c) => c.path);

async function sqlRequest() {
  await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
  await userEvent.type(screen.getByLabelText("Título"), "Telefone de alerta");
  await userEvent.type(screen.getByRole("textbox", { name: "SQL" }), "ALTER TABLE t ADD x int;");
  await userEvent.click(screen.getByRole("tab", { name: /^Rollback/ }));
  await userEvent.type(screen.getByLabelText(/Rollback/), "ALTER TABLE t DROP x;");
}

async function openModal() {
  await userEvent.click(await screen.findByRole("button", { name: "+ Vincular demanda do Jira" }));
  return screen.getByRole("dialog", { name: "Vincular demanda do Jira" });
}

describe("demanda do Jira na nova requisição", () => {
  it("abre em Suas demandas, busca conforme digita, o teclado escolhe e a demanda vai na criação", async () => {
    const calls = fakeApi([...base(), ON,
      { path: "/jira/issues?mine=true", body: { items: [OTHER], next: null } },
      { path: /^\/jira\/issues\?q=telefone/, body: { items: [ISSUE, OTHER], next: null } },
      { method: "POST", path: "/requests", status: 201, body: detail() }, { path: "/requests/7", body: detail() }]);
    renderAt("/requests/new");
    await sqlRequest();
    expect(screen.getByRole("button", { name: "Criar requisição" })).toBeDisabled();  // obrigatória
    expect(screen.getByText("Vincule a demanda do Jira para enviar.")).toBeInTheDocument();
    const dialog = await openModal();
    expect(within(dialog).getByRole("tab", { name: "Suas demandas" })).toHaveAttribute("aria-selected", "true");
    expect(await within(dialog).findByRole("option", { name: /FLA-11702/ })).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Buscar demanda"), "telefone");
    await waitFor(() => expect(within(dialog).getAllByRole("option")).toHaveLength(2));
    const options = within(dialog).getAllByRole("option");
    expect(options[0]).toHaveTextContent("DB-312: Telefone de alerta no Power BI");
    expect(options[0]).toHaveTextContent("[Tech] Database Team • Tarefa");
    expect(within(options[0]).getByText("Em progresso")).toHaveClass("jira-lozenge", "progress");
    expect(options[0].querySelector("img")).toHaveAttribute("src", `/api/v1/jira/icon?path=${encodeURIComponent(ICON)}`);
    expect(searches(calls)).toEqual(["/jira/issues?mine=true", "/jira/issues?q=telefone&mine=true"]);
    await userEvent.keyboard("{ArrowDown}");
    expect(within(dialog).getByRole("button", { name: "Vincular FLA-11702" })).toBeEnabled();
    await userEvent.keyboard("{ArrowUp}{Enter}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "DB-312" })).toHaveAttribute("href", `${BASE}/browse/DB-312`);
    expect(screen.queryByRole("button", { name: "Tirar a demanda DB-312" })).not.toBeInTheDocument();  // obrigatória: só troca

    await userEvent.click(screen.getByRole("button", { name: "Criar requisição" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/requests")).toBe(true));
    expect(calls.find((c) => c.method === "POST" && c.path === "/requests")!.body).toMatchObject({ jira_issue: "DB-312" });
    // a demanda não dispara a prévia de novo nem vai nela
    expect(calls.filter((c) => c.path === "/requests/preview").every((c) => !(c.body as object).hasOwnProperty("jira_issue"))).toBe(true);
  });

  it("aba Todas: vistas por último sem texto, e a próxima página ao descer no fim da lista", async () => {
    const calls = fakeApi([...base(), ON,
      { path: "/jira/issues?mine=true", body: { items: [], next: null } },
      { path: /^\/jira\/issues$/, body: { items: [OTHER], next: null } },
      { path: /^\/jira\/issues\?q=COB-&cursor=p2/, body: { items: [cob(3)], next: null } },
      { path: /^\/jira\/issues\?q=COB-$/, body: { items: [cob(1), cob(2)], next: "p2" } }]);
    renderAt("/requests/new");
    const dialog = await openModal();
    expect(await within(dialog).findByText("Nenhuma demanda com você agora.")).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("tab", { name: "Todas" }));
    expect(await within(dialog).findByText("Vistas por você recentemente no Jira.")).toBeInTheDocument();
    expect(await within(dialog).findByRole("option", { name: /FLA-11702/ })).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText("Buscar demanda"), "COB-");
    await waitFor(() => expect(within(dialog).getAllByRole("option")).toHaveLength(2));
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");  // passou do fim: carrega mais
    await waitFor(() => expect(within(dialog).getAllByRole("option")).toHaveLength(3));
    expect(searches(calls)).toContain("/jira/issues?q=COB-&cursor=p2");
    expect(within(dialog).queryByRole("button", { name: "Carregar mais" })).not.toBeInTheDocument();
  });

  it("sem a conta conectada: convida a conectar e aceita o link colado", async () => {
    fakeApi([...base(), { path: "/jira", body: { ...STATUS, connected: false, account: null, can_paste: true } },
      { path: "/jira/issues/DB-312", body: ISSUE }]);
    renderAt("/requests/new");
    const dialog = await openModal();
    expect(within(dialog).getByRole("link", { name: /Conectar Jira/ })).toHaveAttribute("href", "/api/v1/me/jira/link");
    await userEvent.type(within(dialog).getByLabelText("Link ou chave da demanda"), `${BASE}/browse/DB-312?atlOrigin=x`);
    expect(await within(dialog).findByRole("option", { name: /DB-312/ })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole("button", { name: "Vincular DB-312" }));
    expect(screen.getByRole("link", { name: "DB-312" })).toBeInTheDocument();
  });

  it("mostra o erro do Jira e some quando o Jira não está ligado", async () => {
    fakeApi([...base(), ON, { path: /^\/jira\/issues/, status: 409,
      body: { title: "Conflito", status: 409, detail: "Sua conexão com o Jira expirou." } }]);
    const { unmount } = renderAt("/requests/new");
    const dialog = await openModal();
    expect(await within(dialog).findByText("Sua conexão com o Jira expirou.")).toBeInTheDocument();
    unmount();

    fakeApi([...base(), { path: "/jira", body: { ...STATUS, configured: false, required: false, connected: false, account: null } }]);
    renderAt("/requests/new");
    await screen.findByLabelText("Título");
    await waitFor(() => expect(screen.queryByText(/Demanda no Jira/)).not.toBeInTheDocument());
  });

  it("corrigir só a demanda manda só a demanda (não gera commit novo)", async () => {
    const req = detail({ status: "approved", jira: { key: "DB-312", summary: ISSUE.summary } });
    const calls = fakeApi([...base(), ON, { path: "/requests/7", body: req },
      { path: "/jira/issues?mine=true", body: { items: [OTHER], next: null } },
      { method: "PATCH", path: "/requests/7", body: req }]);
    renderAt("/requests/7/edit");
    await userEvent.click(await screen.findByRole("button", { name: "Trocar" }));
    await userEvent.click(await screen.findByRole("option", { name: /FLA-11702/ }));
    await userEvent.click(screen.getByRole("button", { name: "Salvar correção" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    expect(calls.find((c) => c.method === "PATCH")!.body).toEqual({ jira_issue: "FLA-11702" });
  });
});

describe("demanda do Jira nos detalhes", () => {
  it("cartão com o status de agora, o link no cabeçalho e o botão Abrir no Jira", async () => {
    fakeApi([...base(BIA), ON, { path: "/requests/7", body: detail({ jira: { key: "DB-312", summary: "Título antigo" } }) },
      { path: /^\/jira\/issues\/DB-312$/, body: ISSUE }]);
    renderAt("/requests/7");
    const card = await screen.findByRole("region", { name: "Demanda no Jira" });
    expect(await within(card).findByText("Telefone de alerta no Power BI")).toBeInTheDocument();
    expect(within(card).getByText("Em progresso")).toHaveClass("jira-lozenge", "progress");
    expect(card.querySelector("img.jira-type-icon")).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: /Abrir no Jira/ })).toHaveAttribute("href", `${BASE}/browse/DB-312`);
    expect(within(card).getByRole("link", { name: /Abrir no Jira/ })).toHaveAttribute("target", "_blank");
    await waitFor(() => expect(screen.getByRole("link", { name: "DB-312" })).toHaveAttribute("href", `${BASE}/browse/DB-312`));
  });

  it("com o Jira fora do ar, mostra o título guardado e ainda leva ao Jira", async () => {
    fakeApi([...base(BIA), ON, { path: "/requests/7", body: detail({ jira: { key: "DB-312", summary: "Título guardado" } }) },
      { path: "/jira/issues/DB-312", status: 502, body: { title: "Falha", status: 502 } }]);
    renderAt("/requests/7");
    const card = await screen.findByRole("region", { name: "Demanda no Jira" });
    expect(within(card).getByText("Título guardado")).toBeInTheDocument();
    expect(await within(card).findByText("Não deu para ler o status agora no Jira.")).toBeInTheDocument();
    await waitFor(() => expect(within(card).getByRole("link", { name: /Abrir no Jira/ })).toHaveAttribute("href", `${BASE}/browse/DB-312`));
  });

  it("Ver demanda abre a gaveta: campos, descrição, comentários, o épico e as demandas do épico", async () => {
    const AV = "https://avatar-management--avatars.us-west-2.prod.public.atl-paas.net/acc/48";
    const doc = (text: string) => ({ type: "doc", version: 1, content: [
      { type: "heading", attrs: { level: 1 }, content: [{ type: "text", text: "Objetivo" }] },
      { type: "paragraph", content: [{ type: "text", text, marks: [{ type: "strong" }] },
        { type: "text", text: " link", marks: [{ type: "link", attrs: { href: "javascript:alert(1)" } }] }] }] });
    const EPIC = { ...ISSUE, key: "DB-288", summary: "Protótipo de hub de migrations", type: "TECH Epic", status: "BACKLOG",
      status_category: "new" };
    const child = (key: string, status: string, cat: string) => ({ ...ISSUE, key, summary: `Demanda ${key}`, status,
      status_category: cat, assignee: { name: "Lucas Fiorelli", avatar: null } });
    const DETAILS = { ...ISSUE, description: doc("Saber de qual demanda nasceu"), priority: "Baixa", labels: ["DB"],
      assignee: { name: "Jean Lima", avatar: AV }, reporter: null, created: NOW_ISO, epic: EPIC, children: null,
      comments: [{ author: { name: "Lucas Fiorelli", avatar: null }, created: NOW_ISO, body: doc("Bora") }] };
    const EPIC_DETAILS = { ...EPIC, description: doc("Centralizar"), priority: "Baixa", labels: [], assignee: null, reporter: null,
      created: NOW_ISO, epic: null, comments: [], children: { items: [child("DB-290", "Em validação", "indeterminate"),
        child("DB-292", "BACKLOG", "new")], total: 2, done: 0, in_progress: 1, todo: 1, more: false } };
    const calls = fakeApi([...base(BIA), ON, { path: "/requests/7", body: detail({ jira: { key: "DB-312", summary: "x" } }) },
      { path: /^\/jira\/issues\/DB-312$/, body: ISSUE }, { path: /^\/jira\/issues\/DB-312\/details$/, body: DETAILS },
      { path: /^\/jira\/issues\/DB-288\/details$/, body: EPIC_DETAILS }]);
    renderAt("/requests/7");
    const card = await screen.findByRole("region", { name: "Demanda no Jira" });
    await userEvent.click(within(card).getByRole("button", { name: "Ver demanda" }));
    const drawer = await screen.findByRole("dialog", { name: "Telefone de alerta no Power BI" });
    expect(within(drawer).getByText("Saber de qual demanda nasceu", { selector: "strong" })).toBeInTheDocument();
    expect(within(drawer).getAllByRole("heading", { name: "Objetivo" })[0].tagName).toBe("H3");
    expect(within(drawer).queryByRole("link", { name: "link" })).not.toBeInTheDocument();  // javascript: não vira link
    expect(within(drawer).getByRole("img", { name: "Jean Lima" })).toHaveAttribute("src", expect.stringContaining("/jira/avatar?url="));
    expect(within(drawer).getByLabelText("Lucas Fiorelli")).toHaveTextContent("LF");  // sem foto: as iniciais
    expect(within(drawer).getByText("Bora")).toBeInTheDocument();
    expect(within(drawer).getByRole("link", { name: /Abrir no Jira/ })).toHaveAttribute("href", `${BASE}/browse/DB-312`);

    // o épico abre na própria gaveta, com as demandas dele e o filtro por status
    await userEvent.click(within(drawer).getByRole("button", { name: /Faz parte de TECH Epic/ }));
    expect(await within(drawer).findByRole("heading", { name: "Protótipo de hub de migrations" })).toBeInTheDocument();
    const list = within(drawer).getByRole("region", { name: "Demandas do épico" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(2);
    await userEvent.click(within(list).getByRole("button", { name: "A fazer 1" }));
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);
    expect(within(drawer).getByText("0 concluídas · 1 em andamento · 1 a fazer")).toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole("button", { name: "← DB-312" }));
    expect(await within(drawer).findByRole("heading", { name: "Telefone de alerta no Power BI" })).toBeInTheDocument();
    expect(calls.filter((c) => c.path.endsWith("/details")).map((c) => c.path)).toContain("/jira/issues/DB-288/details");

    // tela cheia e a largura pela borda (setas com o foco nela), guardada no navegador
    await userEvent.click(within(drawer).getByRole("button", { name: "Tela cheia" }));
    expect(drawer).toHaveClass("full");
    expect(within(drawer).queryByRole("separator")).not.toBeInTheDocument();
    await userEvent.click(within(drawer).getByRole("button", { name: "Sair da tela cheia" }));
    const edge = within(drawer).getByRole("separator", { name: "Largura da gaveta" });
    const before = Number(edge.getAttribute("aria-valuenow"));
    edge.focus();
    await userEvent.keyboard("{ArrowLeft}");
    expect(Number(edge.getAttribute("aria-valuenow"))).toBeGreaterThanOrEqual(before);
    expect(localStorage.getItem("hub.jiraDrawerWidth")).not.toBeNull();

    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("sem demanda não há cartão", async () => {
    fakeApi([...base(BIA), ON, { path: "/requests/7", body: detail() }]);
    renderAt("/requests/7");
    await screen.findByRole("heading", { level: 1 });
    expect(screen.queryByRole("region", { name: "Demanda no Jira" })).not.toBeInTheDocument();
  });
});

describe("Integrações → Jira", () => {
  it("sem a conta: o botão Conectar Jira", async () => {
    fakeApi([...base(), { path: "/jira", body: { ...STATUS, connected: false, account: null } }]);
    renderAt("/integrar?aba=jira");
    expect(await screen.findByRole("link", { name: "Conectar Jira" })).toHaveAttribute("href", "/api/v1/me/jira/link");
  });

  it("mostra a conta conectada e o resultado da volta da Atlassian", async () => {
    fakeApi([...base(), ON]);
    renderAt("/integrar?aba=jira&jira=ok");
    expect(await screen.findByText(/Conectado como Ana \(ana@feng.com\)/)).toBeInTheDocument();
    expect(screen.getByText(/Jira conectado/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Desconectar" })).toBeInTheDocument();
  });
});

it("refFrom acha a chave no texto colado", () => {
  expect(refFrom("db-312")).toBe("DB-312");
  expect(refFrom(`${BASE}/browse/COB-147?atlOrigin=x`)).toBe("COB-147");
  expect(refFrom(`${BASE}/jira/software/projects/DB/boards/1?selectedIssue=DB-300`)).toBe("DB-300");
  expect(refFrom("COB-")).toBeNull();
  expect(refFrom("telefone")).toBeNull();
});

it("updatedAgo", () => {
  const now = Date.parse("2026-12-09T12:00:00Z");
  expect(updatedAgo("2026-12-09T11:30:00Z", now)).toBe("há 30 min");
  expect(updatedAgo("2026-12-07T12:00:00Z", now)).toBe("há 2 dias");
  expect(updatedAgo("2026-10-09T12:00:00Z", now)).toBe("há 2 meses");
  expect(updatedAgo("nada", now)).toBe("");
});
