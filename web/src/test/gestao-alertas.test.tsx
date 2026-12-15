import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";
import type {
  AlertCatalog, AlertDiscord, AlertEvent, AlertRule, AlertTemplate, AlertVar,
} from "../alerts/types";
import { ANA, BIA, fakeApi, type Route } from "./fakeApi";
import { renderAt } from "./render";

const GESTOR = { ...BIA, can_manage_users: true };
const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/config", body: { mode: "github", org: "org-x" } },
  { path: /^\/requests/, body: { items: [], next_cursor: null } },
];

const v = (key: string, sample: string): AlertVar => ({ key, label: key, sample });
const MENTIONS = [v("cargos", "<@&900>"), v("pessoas", "<@100000000000000002>")];
const REQ_VARS = [v("requisicao.id", "482"), v("requisicao.titulo", "Índice em pedidos.cliente_id"), v("escopo", "vendas"),
  v("quem_pediu", "<@100000000000000001>"), ...MENTIONS];

const event = (key: string, group: string, label: string, over: Partial<AlertEvent> = {}): AlertEvent => ({
  key, group, label, vars: REQ_VARS, item_vars: [], links: ["requisicao", "fila"], filters: ["scopes", "skip_self"],
  has_requester: true, has_actor: false, periodic: false, ...over,
});
const CATALOG: AlertCatalog = {
  events: [
    event("request.created", "Requisição", "Requisição criada"),
    event("deploy.failed", "Deploy", "Deploy falhou", {
      vars: [...REQ_VARS, v("ambiente", "prod"), v("versao", "37"), v("erro", "ERROR: relation does not exist")],
      filters: ["scopes", "environments", "kinds", "skip_self"], has_actor: true,
    }),
    event("drift.detected", "Drift", "Drift detectado", { vars: [v("banco", "vendas · prod"), ...MENTIONS], links: ["banco"], filters: ["scopes", "colors"], has_requester: false }),
    event("queue.dba_stale", "Fila do DBA", "Parada na Fila do DBA há N horas úteis", {
      vars: [v("quantidade", "3"), v("horas", "6"), ...MENTIONS], item_vars: [v("requisicao.id", "482"), v("horas_parada", "14")],
      links: ["fila"], filters: [], has_requester: false, periodic: true,
    }),
  ],
  links: [{ key: "requisicao", label: "Requisição" }, { key: "fila", label: "Fila do DBA" }, { key: "banco", label: "Banco" }],
  sample_names: { "100000000000000001": "Ana Souza", "100000000000000002": "Bruno Costa" },
};

const DISCORD: AlertDiscord = {
  configured: true, error: null,
  channels: [{ id: "111", name: "alertas-deploy", parent: "Deploy" }, { id: "121", name: "dba", parent: "Banco de dados" }],
  roles: [{ id: "900", name: "database", color: 0x5865f2 }, { id: "901", name: "devs", color: 0 }],
  emojis: [],
};

const PEOPLE = [
  { id: 5, github_login: "gabi", name: "Gabriela Reis", discord_user_id: "300000000000000005" },
  { id: 6, github_login: "sem-discord", name: "Sem Discord", discord_user_id: null },
];

const template = (over: Partial<AlertTemplate> = {}): AlertTemplate => ({
  layout: "v2", color: 0xed4245, emoji: null, content: "", title: "Deploy em {{ambiente}} falhou", title_link: "requisicao",
  author: "", description: "Rodou a versão **{{versao}}** de `{{escopo}}`.", details: [], thumbnail: "", image: "",
  footer: { text: "Hub de Migrations", timestamp: true }, item: "", buttons: [], ...over,
});
const rule = (id: number, over: Partial<AlertRule> = {}): AlertRule => ({
  id, name: `Regra ${String(id).padStart(2, "0")}`, event: "deploy.failed", enabled: true,
  conditions: { scopes: [], environments: [], kinds: [], colors: [], skip_self: false, requester_without_merge: false },
  channel_id: "111", role_ids: [], user_ids: [], mention_user_ids: [], dm_requester: false, dm_actor: false,
  template: template(), params: {}, seed_key: null, created_at: "2026-11-28T12:00:00Z", updated_at: "2026-11-28T12:00:00Z",
  updated_by_login: null, ...over,
});

const many = (n: number) => Array.from({ length: n }, (_, i) => rule(i + 1, i === 3 ? { name: "Drift em prod", event: "drift.detected" } : {}));

const alertRoutes = (rules: AlertRule[], extra: Route[] = []): Route[] => [
  ...base(GESTOR),
  ...extra,
  { path: "/alerts/rules", body: { items: rules } },
  { path: "/alerts/catalog", body: CATALOG },
  { path: "/alerts/discord", body: DISCORD },
  { path: /^\/alerts\/people/, body: { items: PEOPLE } },
  { path: "/scopes", body: { items: [{ scope: "vendas", schema_ready: true }, { scope: "financeiro", schema_ready: true }] } },
];

const openAlerts = async () => {
  renderAt("/gestao");
  await userEvent.click(await screen.findByRole("tab", { name: "Alertas" }));
};
const card = () => screen.getByLabelText("Prévia do card");
const step = (name: string) => userEvent.click(screen.getByRole("button", { name: new RegExp(name) }));

beforeEach(() => { window.history.replaceState(null, "", "/"); });
afterEach(() => { window.history.replaceState(null, "", "/"); });

describe("Gestão > Alertas", () => {
  it("só gestor vê a aba; quem não é gestor volta para as requisições", async () => {
    fakeApi(base(ANA));
    renderAt("/gestao");
    expect(await screen.findByRole("heading", { name: "Requisições" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Alertas" })).not.toBeInTheDocument();
  });

  it("é uma aba da Gestão e abre direto pelo #alertas", async () => {
    window.history.replaceState(null, "", "/#alertas");
    fakeApi(alertRoutes(many(3)));
    renderAt("/gestao");
    expect(await screen.findByRole("tab", { name: "Alertas", selected: true })).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Usuários", "Cargos", "Escopos", "Alertas", "Linter"]);
    expect(await screen.findByText("Regra 01")).toBeInTheDocument();
  });

  it("lista 8 por página, busca por nome ou evento e pagina", async () => {
    fakeApi(alertRoutes(many(19)));
    await openAlerts();
    expect(await screen.findByText("Regra 01")).toBeInTheDocument();
    expect(screen.getAllByRole("switch")).toHaveLength(8);
    expect(screen.getByText("1–8 de 19")).toBeInTheDocument();
    expect(screen.getAllByText("#alertas-deploy").length).toBeGreaterThan(0);

    const pager = screen.getByRole("navigation", { name: "Paginação" });
    await userEvent.click(within(pager).getByRole("button", { name: "3" }));
    expect(screen.getByText("17–19 de 19")).toBeInTheDocument();
    expect(screen.getAllByRole("switch")).toHaveLength(3);

    await userEvent.type(screen.getByRole("searchbox", { name: /Buscar regra/ }), "drift");   // acha pelo nome e pelo evento
    expect(screen.getByText("1–1 de 1")).toBeInTheDocument();
    expect(screen.getByText("Drift em prod")).toBeInTheDocument();
    await userEvent.clear(screen.getByRole("searchbox", { name: /Buscar regra/ }));
    await userEvent.type(screen.getByRole("searchbox", { name: /Buscar regra/ }), "inexistente");
    expect(screen.getByText(/Nenhuma regra com “inexistente”/)).toBeInTheDocument();
  });

  it("o switch liga e desliga a regra pelo PATCH", async () => {
    const r = rule(1);
    const calls = fakeApi(alertRoutes([r, rule(2)], [
      { method: "PATCH", path: "/alerts/rules/1", body: { ...r, enabled: false } },
    ]));
    await openAlerts();
    const sw = await screen.findByRole("switch", { name: "Ativa: Regra 01" });
    expect(sw).toHaveAttribute("aria-checked", "true");
    await userEvent.click(sw);
    await waitFor(() => expect(screen.getByRole("switch", { name: "Ativa: Regra 01" })).toHaveAttribute("aria-checked", "false"));
    expect(calls.find((c) => c.method === "PATCH")).toMatchObject({ path: "/alerts/rules/1", body: { enabled: false } });
  });

  it("a busca do combobox de eventos filtra e agrupa", async () => {
    fakeApi(alertRoutes([]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Nova regra" }));
    await userEvent.click(screen.getByRole("combobox", { name: "Evento" }));
    expect(screen.getAllByRole("option")).toHaveLength(4);
    expect(screen.getByRole("group", { name: "Deploy" })).toBeInTheDocument();

    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar evento" }), "dri");
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Drift detectado"]);
    await userEvent.clear(screen.getByRole("searchbox", { name: "Buscar evento" }));
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar evento" }), "fila");   // pelo grupo também
    expect(screen.getAllByRole("option")).toHaveLength(1);
    await userEvent.type(screen.getByRole("searchbox", { name: "Buscar evento" }), "zzz");
    expect(screen.getByText(/Nenhum evento com/)).toBeInTheDocument();
  });

  it("a prévia troca {{variáveis}} pelos exemplos e acompanha o que se digita", async () => {
    fakeApi(alertRoutes([rule(1, { role_ids: ["900"] })]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Regra 01" }));
    await step("Mensagem");

    expect(within(card()).getByText("Deploy em prod falhou")).toBeInTheDocument();
    expect(within(card()).getByText("37")).toBeInTheDocument();          // **{{versao}}** em negrito
    expect(within(card()).getByText("vendas")).toBeInTheDocument();      // `{{escopo}}` em código
    expect(card().textContent).not.toContain("{{");

    const title = screen.getByRole("textbox", { name: "Título" });
    fireEvent.change(title, { target: { value: "Quem pediu: {{quem_pediu}} {{cargos}}" } });
    expect(within(card()).getByText("@Ana Souza")).toBeInTheDocument();  // <@id> vira o nome do catálogo
    expect(within(card()).getByText("@database")).toBeInTheDocument();   // o cargo que a regra marca

    fireEvent.change(title, { target: { value: "{{nao_existe}}" } });
    expect(screen.getByText(/não existe neste evento/)).toBeInTheDocument();
    expect(screen.getByTestId("limite")).toHaveTextContent("Componentes");
  });

  it("insere a variável onde está o cursor e o card selecionado troca o painel", async () => {
    fakeApi(alertRoutes([rule(1)]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Regra 01" }));
    await step("Mensagem");

    await userEvent.click(within(card()).getByRole("button", { name: "Editar: descrição" }));
    const desc = screen.getByRole("textbox", { name: "Descrição" }) as HTMLTextAreaElement;
    desc.focus();
    desc.setSelectionRange(0, 0);
    fireEvent.select(desc);
    await userEvent.click(screen.getByRole("button", { name: "{{quem_pediu}}" }));
    expect(desc.value).toBe("{{quem_pediu}}Rodou a versão **{{versao}}** de `{{escopo}}`.");
    expect(within(card()).getByText("@Ana Souza")).toBeInTheDocument();
  });

  it("trocar o layout muda o card", async () => {
    fakeApi(alertRoutes([rule(1, { template: template({ author: "{{quem_pediu}}", details: [
      { kind: "field", name: "Escopo", value: "{{escopo}}", inline: true }, { kind: "code", name: "Erro", value: "{{erro}}", inline: false }] }) })]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Regra 01" }));
    await step("Mensagem");

    expect(card().querySelector(".dc-v2")).not.toBeNull();
    expect(card().querySelector(".dc-embed")).toBeNull();
    await userEvent.click(screen.getByRole("radio", { name: "Layout antigo" }));
    expect(card().querySelector(".dc-embed")).not.toBeNull();
    expect(card().querySelector(".dc-v2")).toBeNull();
    expect(card().querySelector(".dc-fields")).not.toBeNull();     // os detalhes viram campos
    expect(screen.getByTestId("limite")).toHaveTextContent(/Embed \d+\/6000 caracteres · 2\/25 campos/);
    await userEvent.click(screen.getByRole("radio", { name: "Layout novo" }));
    expect(card().querySelector(".dc-v2")).not.toBeNull();
  });

  it("salva a regra nova mandando o RuleIn certo", async () => {
    const created = rule(30, { name: "Meu alerta" });
    const calls = fakeApi(alertRoutes([], [{ method: "POST", path: "/alerts/rules", status: 201, body: created }]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Nova regra" }));

    await userEvent.type(screen.getByRole("textbox", { name: "Nome da regra" }), "Meu alerta");
    await userEvent.click(screen.getByRole("combobox", { name: "Evento" }));
    await userEvent.click(screen.getByRole("option", { name: "Deploy falhou" }));
    await userEvent.click(screen.getByRole("button", { name: "prod" }));
    await userEvent.click(screen.getByRole("button", { name: "Próximo" }));

    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Canal" }), "111");
    await userEvent.click(screen.getByRole("button", { name: "@database" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "Quem pediu" }));
    await userEvent.click(screen.getByRole("searchbox", { name: "Adicionar pessoa" }));
    expect(await screen.findByRole("option", { name: /Sem Discord/ })).toBeDisabled();
    await userEvent.click(await screen.findByRole("option", { name: /Gabriela Reis/ }));
    expect(screen.getByRole("checkbox", { name: "DM para Gabriela Reis" })).toBeChecked();
    await userEvent.click(screen.getByRole("button", { name: "Próximo" }));

    fireEvent.change(screen.getByRole("textbox", { name: "Título" }), { target: { value: "Deploy {{ambiente}} falhou" } });
    await userEvent.click(screen.getByRole("button", { name: "Salvar regra" }));

    await screen.findByText("Regra “Meu alerta” salva.");
    const post = calls.find((c) => c.method === "POST");
    expect(post?.path).toBe("/alerts/rules");
    expect(post?.body).toEqual({
      name: "Meu alerta", event: "deploy.failed", enabled: true,
      conditions: { scopes: [], environments: ["prod"], kinds: [], colors: [], skip_self: false, requester_without_merge: false },
      channel_id: "111", role_ids: ["900"], user_ids: [5], mention_user_ids: [], dm_requester: true, dm_actor: false,
      template: {
        layout: "v2", color: 0x5865f2, emoji: null, content: "", title: "Deploy {{ambiente}} falhou", title_link: "", author: "",
        description: "", details: [], thumbnail: "", image: "", footer: { text: "Hub de Migrations", timestamp: true },
        item: "", buttons: [],
      },
      params: {},
    });
  });

  it("não salva sem nome e mostra o erro da API na tela", async () => {
    const calls = fakeApi(alertRoutes([], [{
      method: "POST", path: "/alerts/rules", status: 422, body: { title: "Dados inválidos", detail: "escolha pelo menos um destino" },
    }]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Nova regra" }));
    await userEvent.click(screen.getByRole("button", { name: "Salvar regra" }));
    expect(await screen.findByText("Dê um nome para a regra.")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST")).toBe(false);

    await userEvent.type(screen.getByRole("textbox", { name: "Nome da regra" }), "Sem destino");
    await userEvent.click(screen.getByRole("button", { name: "Salvar regra" }));
    expect(await screen.findByText(/escolha pelo menos um destino/)).toBeInTheDocument();
  });

  describe("Enviar teste", () => {
    let confirm: MockInstance<(message?: string) => boolean>;
    beforeEach(() => { confirm = vi.spyOn(window, "confirm"); });

    it("pede confirmação dizendo para onde vai, e só então chama a API", async () => {
      const calls = fakeApi(alertRoutes([rule(1)], [
        { method: "POST", path: "/alerts/test", body: { sent: [{ kind: "channel", to: "111" }] } },
      ]));
      await openAlerts();
      await userEvent.click(await screen.findByRole("button", { name: "Editar Regra 01" }));

      confirm.mockReturnValue(false);
      await userEvent.click(screen.getByRole("button", { name: "Enviar teste ao canal" }));
      expect(confirm).toHaveBeenCalledTimes(1);
      expect(String(confirm.mock.calls[0][0])).toContain("#alertas-deploy");
      expect(calls.some((c) => c.path === "/alerts/test")).toBe(false);

      confirm.mockReturnValue(true);
      await userEvent.click(screen.getByRole("button", { name: "Enviar teste ao canal" }));
      await screen.findByText("Teste enviado para #alertas-deploy.");
      const post = calls.find((c) => c.path === "/alerts/test");
      expect(post?.body).toMatchObject({ target: "channel", rule: { event: "deploy.failed", channel_id: "111" } });
    });

    it("o teste para mim também confirma antes, e mostra o erro do Discord", async () => {
      const calls = fakeApi(alertRoutes([rule(1)], [
        { method: "POST", path: "/alerts/test", status: 409, body: { title: "Conflito", detail: "Vincule a sua conta do Discord." } },
      ]));
      await openAlerts();
      await userEvent.click(await screen.findByRole("button", { name: "Editar Regra 01" }));
      confirm.mockReturnValue(true);
      await userEvent.click(screen.getByRole("button", { name: "Enviar teste para mim" }));
      expect(String(confirm.mock.calls[0][0])).toContain("você");
      expect(await screen.findByText("Vincule a sua conta do Discord.")).toBeInTheDocument();
      expect(calls.find((c) => c.path === "/alerts/test")?.body).toMatchObject({ target: "me" });
    });
  });

  it("exclui a regra só depois de confirmar", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = fakeApi(alertRoutes([rule(1), rule(2)], [{ method: "DELETE", path: "/alerts/rules/1", status: 204 }]));
    await openAlerts();
    await userEvent.click(await screen.findByRole("button", { name: "Editar Regra 01" }));
    await userEvent.click(screen.getByRole("button", { name: "Excluir regra" }));
    expect(confirm).toHaveBeenCalled();
    await screen.findByText("Regra “Regra 01” excluída.");
    expect(calls.some((c) => c.method === "DELETE" && c.path === "/alerts/rules/1")).toBe(true);
    expect(screen.queryByText("Regra 01")).not.toBeInTheDocument();
  });
});
