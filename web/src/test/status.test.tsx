import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { duration } from "../pages/Status";
import type { StatusOverview, StatusProcess } from "../types";
import { ANA, BIA, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();
const GESTOR = { ...BIA, can_manage_users: true };

const proc = (o: Partial<StatusProcess> & Pick<StatusProcess, "service">): StatusProcess => ({
  state: "idle", instance: `hub-${o.service}-1`, instances: [], started_at: ago(3600), seen_at: ago(2), now: null, queue_count: 0, queue: [],
  recent: [], history: [], avg_seconds: null, last_24h: null, last_hour: null, attention: [], last_release: null, ...o,
});

const DATA: StatusOverview = {
  generated_at: ago(0),
  processes: [
    proc({
      service: "checker", state: "working", avg_seconds: 110, queue_count: 3,
      history: [{ ok: true, at: ago(900) }, { ok: false, at: ago(600) }],
      now: {
        kind: "check", since: ago(30), title: "#1284 Coluna email_verificado", detail: "whitelabel · dev-ana · commit a3f9c21",
        request_id: 1284, branch: null, deploy: null,
        steps: [{ name: "preparar", status: "passed", seconds: 3.2 }, { name: "dry-run", status: "passed", seconds: 1 },
          { name: "lint", status: "running", seconds: null }, { name: "aplicar", status: "todo", seconds: null },
          { name: "desfazer", status: "todo", seconds: null }, { name: "reaplicar", status: "todo", seconds: null }],
      },
      queue: [{ kind: "check", title: "#1290 Índice em pedidos", detail: "whitelabel · dev-ana", since: ago(120), request_id: 1290, error: null }],
      recent: [{ kind: "check", text: "#1280 passou", at: ago(300), outcome: "ok", request_id: 1280 }],
    }),
    proc({
      service: "publisher", queue_count: 1, last_24h: 14, last_release: "1.6",
      queue: [{ kind: "publish", title: "#1279 Coluna cpf", detail: null, since: ago(360), request_id: 1279, error: "! [rejected] non-fast-forward" }],
      attention: [{ request_id: 1279, title: "#1279 Coluna cpf", error: "! [rejected] non-fast-forward", since: ago(360) }],
    }),
    proc({
      service: "deployer", state: "working", avg_seconds: 12,
      now: {
        kind: "deploy", since: ago(20), title: "acme · prod", detail: "pedido por dba-bia", request_id: 1200, branch: null, steps: [],
        deploy: { kind: "apply", version: "1.4", done: 5, total: 83, current: "#1200 Tabela de cupons",
          segments: [{ label: "1.2", total: 40, done: 5 }, { label: "1.3", total: 30, done: 0 }, { label: "1.4", total: 13, done: 0 }] },
      },
    }),
    proc({ service: "notifier", state: "down", seen_at: ago(600), last_hour: 0 }),
  ],
};

const routes = (me: unknown, body: StatusOverview = DATA) => [
  { path: "/me", body: me }, { path: "/auth/config", body: { mode: "github", org: "x" } },
  { path: "/requests/counts", body: { counts: {} } }, { path: "/status", body },
];

describe("status", () => {
  it("só gestor vê o item no menu e a página", async () => {
    fakeApi(routes(ANA));
    renderAt("/status");
    expect(await screen.findByText("Início", { selector: "h1" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: /Status/ })).toBeNull();
  });

  it("mostra os 4 cartões e o aviso de quem está sem sinal", async () => {
    fakeApi(routes(GESTOR));
    renderAt("/status");
    expect(await screen.findByRole("link", { name: /Status/ })).toBeTruthy();
    const cards = await screen.findAllByRole("button", { pressed: false });
    expect(cards.map((c) => c.querySelector("strong")?.textContent)).toEqual(["Checker", "Publisher", "Deployer", "Notifier"]);
    expect(screen.getByRole("status", { name: "" }).textContent).toContain("Notifier sem sinal");
    expect(within(cards[0]).getByText("trabalhando")).toBeTruthy();
    expect(within(cards[0]).getByText("~1:50 por check")).toBeTruthy();
    expect(within(cards[3]).getByText("sem sinal")).toBeTruthy();
  });

  it("o hub inteiro de pé: aviso verde", async () => {
    fakeApi(routes(GESTOR, { ...DATA, processes: DATA.processes.map((p) => (p.service === "notifier" ? { ...p, state: "idle" } : p)) }));
    renderAt("/status");
    expect((await screen.findByText("O hub está funcionando")).closest(".st-banner")?.textContent).toContain("2 processos trabalhando, 2 em dia · 4 itens nas filas");
  });

  it("com a fila atrasada, mostra as instâncias extras do checker", async () => {
    const [checker, ...rest] = DATA.processes;
    const beat = { started_at: ago(60), seen_at: ago(1) };
    const now = { ...checker.now!, title: "#1290 Índice em pedidos", request_id: 1290 };
    const scaled: StatusProcess = { ...checker, instances: [
      { ...beat, instance: checker.instance!, state: "working", now: checker.now },
      { ...beat, instance: `${checker.instance}/2`, state: "working", now },
      { ...beat, instance: `${checker.instance}/3`, state: "idle", now: null },
    ] };
    fakeApi(routes(GESTOR, { ...DATA, processes: [scaled, ...rest] }));
    renderAt("/status?p=checker");
    const panel = await screen.findByRole("region", { name: "Detalhes do Checker" });
    expect(screen.getByText("2 trabalhando")).toBeTruthy();
    expect(within(panel).getByText("Outras instâncias · 2")).toBeTruthy();
    expect(within(panel).getAllByRole("link", { name: "#1290 Índice em pedidos" })).toHaveLength(2);   // a extra e a fila
    expect(within(panel).getByText(/no passo lint/)).toBeTruthy();
    expect(within(panel).getByText("Parada")).toBeTruthy();
  });

  it("o checker abre embaixo com os passos do check e a fila", async () => {
    fakeApi(routes(GESTOR));
    renderAt("/status");
    fireEvent.click((await screen.findByText("Checker")).closest("button")!);
    const panel = await screen.findByRole("region", { name: "Detalhes do Checker" });
    expect(within(panel).getByText("Check rodando")).toBeTruthy();
    expect(within(panel).getByText("2 de 6 passos")).toBeTruthy();
    expect(within(panel).getByRole("link", { name: "#1290 Índice em pedidos" }).getAttribute("href")).toBe("/requests/1290");
    expect(within(panel).getByText("#1280 passou")).toBeTruthy();
    fireEvent.click(within(panel).getByRole("button", { name: "Fechar" }));
    expect(screen.queryByRole("region", { name: "Detalhes do Checker" })).toBeNull();
  });

  it("o deployer mostra o lote por versão; o publisher, o erro de Git", async () => {
    fakeApi(routes(GESTOR));
    renderAt("/status?p=deployer");
    const panel = await screen.findByRole("region", { name: "Detalhes do Deployer" });
    expect(within(panel).getByText("Agora · acme · prod")).toBeTruthy();
    expect(within(panel).getByText("Aplicando a 1.4")).toBeTruthy();
    expect(panel.textContent).toContain("5 de 83 requisições");
    fireEvent.click(screen.getByText("Publisher").closest("button")!);
    const publisher = await screen.findByRole("region", { name: "Detalhes do Publisher" });
    expect(within(publisher).getByText("Precisa de atenção")).toBeTruthy();
    expect(within(publisher).getAllByText("! [rejected] non-fast-forward").length).toBeGreaterThan(0);
  });

  it("duração curta e longa", () => {
    expect(duration(12.4)).toBe("~12 s");
    expect(duration(110)).toBe("~1:50");
    expect(duration(null)).toBeNull();
  });
});
