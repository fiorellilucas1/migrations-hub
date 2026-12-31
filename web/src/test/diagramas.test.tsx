import { fireEvent, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { ANA, DEV_USERS, fakeApi, SCHEMA_ROUTE } from "./fakeApi";
import { renderAt } from "./render";

const items = [
  { scope: "whitelabel", schema_ready: true, configured: true },
  { scope: "clientea", schema_ready: false, configured: true },
  { scope: "fantasma", schema_ready: true, configured: false },   // só citado numa requisição
];
const routes = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }, { path: "/scopes", body: { items } }, SCHEMA_ROUTE];

describe("diagramas", () => {
  beforeEach(() => localStorage.clear());

  it("lista o whitelabel e só os escopos cadastrados no hub", async () => {
    fakeApi(routes);
    renderAt("/diagramas");
    expect(await screen.findByRole("link", { name: /whitelabel/ })).toHaveAttribute("href", "/diagramas/whitelabel");
    expect(screen.getByText("clientea")).toBeInTheDocument();
    expect(screen.queryByText("fantasma")).toBeNull();
  });

  it("recusa pelo endereço um escopo que não está cadastrado", async () => {
    fakeApi(routes);
    renderAt("/diagramas/fantasma");
    expect(await screen.findByText("O escopo fantasma não está cadastrado no hub.")).toBeInTheDocument();
  });

  it("abre no mapa de pontos, com os totais e os schemas na faixa", async () => {
    fakeApi(routes);
    const { container } = renderAt("/diagramas/whitelabel");
    const schema = await screen.findByRole("link", { name: /^Abrir iam, / });
    expect(schema).toHaveAttribute("href", "/diagramas/whitelabel/iam");
    expect(container.querySelector('.dg-table[data-id="iam.member"]')).not.toBeNull();
    expect(screen.getByText(/^tabelas: \d+$/)).toBeInTheDocument();
    expect(screen.getByText(/^schemas: \d+$/)).toBeInTheDocument();
  });

  it("passar o mouse num schema da faixa acende ele no mapa", async () => {
    fakeApi(routes);
    const { container } = renderAt("/diagramas/whitelabel");
    await userEvent.hover(await screen.findByRole("link", { name: /^Abrir iam, / }));
    expect(container.querySelector('.dg-group[data-schema="iam"]')).toHaveClass("on");
    await userEvent.unhover(screen.getByRole("link", { name: /^Abrir iam, / }));
    expect(container.querySelector('.dg-group[data-schema="iam"]')).not.toHaveClass("on");
  });

  it("só as tabelas são pontos do mapa: nenhuma coluna aparece, e o granulado não tem nome", async () => {
    fakeApi(routes);
    const { container } = renderAt("/diagramas/whitelabel");
    await screen.findByRole("link", { name: /^Abrir iam, / });
    const total = Number(screen.getByText(/^tabelas: \d+$/).textContent!.replace(/\D/g, ""));
    expect(container.querySelectorAll(".dg-group .dg-table")).toHaveLength(total);
    expect(container.querySelectorAll(".dg-points [data-column], .dg-field[data-id], .dg-grain[data-id]")).toHaveLength(0);
  });

  it("clicar no schema aproxima o mapa, e Schema inteiro mostra os cartões", async () => {
    const calls = fakeApi(routes);
    const { container } = renderAt("/diagramas/whitelabel");
    const link = await screen.findByRole("link", { name: /^Abrir iam, / }), drawing = container.querySelector(".dg-points");
    await userEvent.click(link);
    expect(await screen.findByRole("heading", { name: "iam" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mapa de pontos" })).toHaveAttribute("aria-pressed", "true");
    expect(container.querySelector(".dg-points")).toBe(drawing);   // o mesmo desenho: só a câmera anda
    await userEvent.click(screen.getByRole("button", { name: "Schema inteiro" }));
    expect(container.querySelector(".dg-points")).toBeNull();
    expect(container.querySelector('.dg-card[data-id="iam.member"]')).not.toBeNull();
    expect(calls.filter((c) => c.path === "/scopes/whitelabel/schema")).toHaveLength(1);
  });

  it("achar uma tabela pela busca abre ela no centro, sem recarregar o diagrama", async () => {
    const calls = fakeApi(routes);
    renderAt("/diagramas/whitelabel");
    await screen.findByRole("link", { name: /^Abrir iam, / });
    await userEvent.type(screen.getByRole("combobox", { name: "Buscar tabela ou coluna" }), "member{Enter}");
    expect(await screen.findByRole("heading", { name: "member" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Foco na tabela" })).toHaveAttribute("aria-pressed", "true");
    expect(calls.filter((c) => c.path === "/scopes/whitelabel/schema")).toHaveLength(1);
  });

  it("não tem mais o Explorar, e um link antigo dele abre o foco da tabela", async () => {
    fakeApi(routes);
    renderAt("/diagramas/whitelabel/iam.member/explorar");
    expect(await screen.findByRole("heading", { name: "member" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Foco na tabela" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText(/Explorar/)).toBeNull();
  });

  it("explica 1 nível e 2 níveis, e não oferece relação deduzida", async () => {
    fakeApi(routes);
    renderAt("/diagramas/whitelabel/iam.member");
    expect(await screen.findByRole("button", { name: "1 nível" })).toHaveAccessibleDescription(/ligadas direto a esta/);
    expect(screen.getByRole("button", { name: "2 níveis" })).toHaveAccessibleDescription(/ligadas a elas/);
    expect(screen.queryByText(/inferida/)).toBeNull();
  });

  it("os detalhes começam recolhidos, com as listas fechadas, e abertos continuam na próxima visita", async () => {
    fakeApi(routes);
    const { unmount } = renderAt("/diagramas/whitelabel/iam.member");
    await userEvent.click(await screen.findByRole("button", { name: "Mostrar detalhes" }));
    const panel = screen.getByRole("complementary", { name: "Detalhes" }), lists = [...panel.querySelectorAll("details")];
    expect(lists.map((d) => d.querySelector("summary")!.textContent)).toEqual([expect.stringMatching(/^Referencia \(\d+\)$/), expect.stringMatching(/^É referenciada por \(\d+\)$/), expect.stringMatching(/^Colunas \(\d+\)$/)]);
    expect(lists.some((d) => d.open)).toBe(false);
    unmount();
    renderAt("/diagramas/whitelabel/iam.member");
    await userEvent.click(await screen.findByRole("button", { name: "Recolher detalhes" }));
    expect(screen.queryByRole("complementary", { name: "Detalhes" })).toBeNull();
  });

  it("Voltar leva à tela anterior e Início, ao mapa com todos os schemas", async () => {
    fakeApi(routes);
    renderAt("/diagramas/whitelabel");
    await userEvent.click(await screen.findByRole("link", { name: /^Abrir iam, / }));
    await userEvent.click(screen.getByRole("button", { name: "Schema inteiro" }));
    await userEvent.click(screen.getByRole("button", { name: "Voltar" }));
    expect(screen.getByRole("button", { name: "Mapa de pontos" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "Foco na tabela" }));
    await userEvent.click(screen.getByRole("button", { name: "Início" }));
    expect(await screen.findByRole("heading", { name: "whitelabel" })).toBeInTheDocument();
  });

  it("aberto direto pelo endereço, Voltar sobe um nível em vez de sair do hub", async () => {
    fakeApi(routes);
    renderAt("/diagramas/whitelabel/iam.member");
    await userEvent.click(await screen.findByRole("button", { name: "Voltar" }));
    expect(await screen.findByRole("heading", { name: "iam" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Voltar" }));   // sobe de novo, não volta para a tabela
    expect(await screen.findByRole("heading", { name: "whitelabel" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Voltar" }));
    expect(await screen.findByRole("heading", { name: "Diagramas" })).toBeInTheDocument();
  });

  it("o foco que chega com o clique não troca os nomes: o primeiro clique num schema vale", async () => {
    fakeApi(routes);
    const { container } = renderAt("/diagramas/whitelabel");
    await screen.findByRole("link", { name: /^Abrir iam, / });
    const svg = container.querySelector(".dg-stage svg")!, name = () => container.querySelector('.dg-name[data-schema="iam"]')!;
    fireEvent.focusIn(name());   // teclado: acende o schema
    const before = name();
    fireEvent.pointerDown(before);
    fireEvent.focusOut(before);
    fireEvent.focusIn(svg);
    expect(name()).toBe(before);
  });

  it("SVG e PNG ficam no ícone de download: abrem com o mouse ou no clique e fecham com Esc", async () => {
    fakeApi(routes);
    renderAt("/diagramas/whitelabel");
    const icon = await screen.findByRole("button", { name: "Baixar esta vista" });
    expect(screen.queryByRole("button", { name: /^(SVG|PNG)/ })).toBeNull();
    await userEvent.hover(icon);
    expect(screen.getAllByRole("button", { name: /^(SVG|PNG)/ })).toHaveLength(2);
    await userEvent.click(icon);   // quem passa o mouse e clica não pode ver a lista sumir
    expect(icon).toHaveAttribute("aria-expanded", "true");
    await userEvent.keyboard("{Escape}");
    expect(icon).toHaveAttribute("aria-expanded", "false");
  });

  it("esconder um tipo tira as tabelas do mapa sem mover as outras, e a tabela escondida avisa", async () => {
    const body = structuredClone(SCHEMA_ROUTE.body) as { schemas: { name: string; tables: { name: string }[] }[] };
    const iam = body.schemas.find((s) => s.name === "iam")!;
    iam.tables.push({ ...iam.tables[0], name: "member_bkp" });
    fakeApi([...routes.slice(0, 3), { ...SCHEMA_ROUTE, body }]);
    const { container } = renderAt("/diagramas/whitelabel");
    await screen.findByRole("link", { name: /^Abrir iam, / });
    const places = () => Object.fromEntries([...container.querySelectorAll(".dg-table")].map((c) => [c.getAttribute("data-id"), `${c.getAttribute("cx")},${c.getAttribute("cy")}`]));
    const { "iam.member_bkp": gone, ...rest } = places();
    expect(gone).toBeDefined();
    await userEvent.click(screen.getByRole("button", { name: /Esconder tabelas/ }));
    expect(screen.getByRole("checkbox", { name: /Temporárias/ })).toBeDisabled();
    await userEvent.click(screen.getByRole("checkbox", { name: /Backup e cópias/ }));
    expect(places()).toEqual(rest);
    await userEvent.type(screen.getByRole("combobox", { name: "Buscar tabela ou coluna" }), "member_bkp");
    expect(screen.getByText("Nenhuma tabela ou coluna com esse nome.")).toBeInTheDocument();
  });
});
