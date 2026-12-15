import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LiveCheck } from "../components/LiveCheck";
import { GitHubAvatar, initialsOf } from "../components/Person";
import { timeAgo } from "../time";
import type { Overview } from "../types";
import { ANA, BIA, checkRun, detail, fakeApi, TARGETS } from "./fakeApi";
import { renderAt } from "./render";

const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
const wait = (o: Partial<Overview["waiting"][number]>): Overview["waiting"][number] => ({ kind: "review", title: "T", since: ago(40), request_id: null,
  target_database_id: null, jira_key: null, who: null, irreversible: false, count: null, versions: [], ...o });
const DATA: Overview = {
  stages: { in_checks: 1, awaiting_dba: 4, oldest_awaiting_dba: ago(125), approved: 0, open_requests: 3, open_releases: 1, pending_deploys: 4, pending_targets: 2 },
  waiting: [
    wait({ title: "Remover coluna", request_id: 12, who: "dev-ana", irreversible: true }),
    wait({ kind: "drift_fix", title: "clientea/dev", target_database_id: 1 }),
    wait({ kind: "close_release", title: "Demanda", jira_key: "DB-104", count: 3 }),
    wait({ kind: "deploy", title: "clientea/prod", since: null, target_database_id: 2, versions: ["1.3", "1.4"] }),
  ],
  waiting_total: 6,
  mine: [
    { id: 1, title: "E-mail", status: "merged", retesting: false, updated_at: ago(60), release_label: "1.2", missing_targets: 0 },
    { id: 2, title: "Índice", status: "merged", retesting: false, updated_at: ago(60), release_label: "1.4", missing_targets: 3 },
    { id: 3, title: "Endereço", status: "awaiting_dba", retesting: false, updated_at: ago(60), release_label: null, missing_targets: null },
    { id: 5, title: "Telefone", status: "awaiting_dba", retesting: true, updated_at: ago(60), release_label: null, missing_targets: null },
  ],
  targets: TARGETS,
  events: [{ kind: "deployed", title: "1.4 em clientea/dev", who: "dba-bia", at: ago(18), request_id: null, target_database_id: 1 },
    { kind: "rejected", title: "Telefone", who: null, at: ago(300), request_id: 4, target_database_id: null }],
};
const base = (me: unknown) => [{ path: "/me", body: me }, { path: "/auth/config", body: { mode: "github", org: "x" } },
  { path: "/requests/counts", body: { counts: { awaiting_dba: 4, merged: 2 } } }];

describe("home", () => {
  it("mostra as etapas, o que espera, as minhas, os eventos e os bancos", async () => {
    fakeApi([...base(BIA), { path: "/overview", body: DATA }]);
    renderAt("/");
    expect(await screen.findByText("6 coisas esperando você")).toBeInTheDocument();
    const stages = screen.getByRole("navigation", { name: "Da requisição ao banco" });
    expect(within(stages).getByRole("link", { name: /Esperando o DBA/ })).toHaveAttribute("href", "/review");
    expect(within(stages).getByText("a mais antiga há 2 h")).toBeInTheDocument();

    expect(within(stages).queryByRole("link", { name: /Aprovadas/ })).not.toBeInTheDocument();

    const waits = screen.getByRole("region", { name: "Esperando você" });
    expect(within(waits).getByText("#12, dev-ana, há 40 min. Operação irreversível")).toBeInTheDocument();
    expect(within(waits).getByRole("link", { name: "Revisar: Correção de drift em clientea/dev" })).toHaveAttribute("href", "/databases/1#drift");
    expect(within(waits).getByText("3 requisições aprovadas")).toBeInTheDocument();
    expect(within(waits).getByText("versões 1.3 e 1.4 já podem ir")).toBeInTheDocument();
    expect(within(waits).getByText("E mais 2.")).toBeInTheDocument();

    const mine = screen.getByRole("region", { name: "Suas requisições" });
    expect(within(mine).getByText("em todos os bancos")).toBeInTheDocument();
    expect(within(mine).getByText("falta em 3 bancos")).toBeInTheDocument();
    expect(within(mine).getByText("aguardando DBA")).toBeInTheDocument();
    // em awaiting_dba, mas sendo testada de novo: fora da fila, aparece como em checks
    expect(within(mine).getByText("testando de novo")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "O que aconteceu" })).getByText("reprovada pelo check")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "clientea/dev: 1.2, com drift" })).toHaveAttribute("href", "/databases/1");
  });

  it("sem nada esperando, diz que está em dia; dev vai para a lista e não para a fila", async () => {
    fakeApi([...base(ANA), { path: "/overview", body: { ...DATA, waiting: [], waiting_total: 0, mine: [] } }]);
    renderAt("/");
    expect(await screen.findByText("Nada esperando você")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Esperando o DBA/ })).toHaveAttribute("href", "/requests?status=awaiting_dba");
    expect(screen.queryByRole("region", { name: "Suas requisições" })).not.toBeInTheDocument();
  });

  it("o menu mostra quantas esperam o DBA, só para DBA", async () => {
    fakeApi([...base(BIA), { path: "/overview", body: DATA }]);
    renderAt("/");
    const menu = await screen.findByRole("navigation", { name: "Principal" });
    expect(await within(menu).findByTitle("4 esperando o DBA")).toHaveTextContent("4");
    expect(within(menu).getByRole("link", { name: "Fila do DBA" })).toHaveAttribute("href", "/review");
  });

  it("link antigo com filtro na raiz abre a lista filtrada", async () => {
    const calls = fakeApi([...base(ANA), { path: /^\/requests\?/, body: { items: [], next_cursor: null } }]);
    renderAt("/?status=approved");
    expect(await screen.findByRole("heading", { name: "Requisições" })).toBeInTheDocument();
    await waitFor(() => expect(calls.some((c) => c.path.startsWith("/requests?status=approved"))).toBe(true));
  });
});

describe("check ao vivo", () => {
  it("mostra os passos terminados e o que está rodando", async () => {
    const run = checkRun({ status: "running", finished_at: null, result: null, progress: [
      { name: "preparar", status: "passed", seconds: 0.9 }, { name: "dry-run", status: "passed", seconds: 0.4 }] });
    const d = detail({ status: "checking" });
    fakeApi([...base(BIA), { path: "/requests/7", body: { ...d, migrations: [{ ...d.migrations[0], check_runs: [run] }] } }]);
    renderAt("/requests/7");
    const live = await screen.findByRole("region", { name: "Check ao vivo" });
    expect(within(live).getByText("2 de 6 passos")).toBeInTheDocument();
    const rows = within(live).getAllByRole("listitem");
    expect(rows.map((r) => r.className)).toEqual(["passed", "passed", "now", "", "", ""]);
    expect(rows[0]).toHaveTextContent("preparar0.9 s");
  });

  it("o lint com achado já aparece como aviso enquanto o check roda", async () => {
    const run = checkRun({ status: "running", finished_at: null, result: null, progress: [
      { name: "preparar", status: "passed", seconds: 0.9 }, { name: "dry-run", status: "passed", seconds: 0.4 },
      { name: "lint", status: "passed", seconds: 0, findings: 1 }] });
    const d = detail({ status: "checking" });
    fakeApi([...base(BIA), { path: "/requests/7", body: { ...d, migrations: [{ ...d.migrations[0], check_runs: [run] }] } }]);
    renderAt("/requests/7");
    const live = await screen.findByRole("region", { name: "Check ao vivo" });
    const lint = within(live).getAllByRole("listitem")[2];
    expect(lint).toHaveClass("warn");
    expect(lint).toHaveTextContent("1 achado");
    expect(screen.getByRole("button", { name: "Check #3" }).querySelectorAll(".seg")[2]).toHaveClass("warn");
  });

  it("quando termina, mostra o resultado e só depois sai; check já terminado não mostra nada", () => {
    vi.useFakeTimers();
    try {
      const running = checkRun({ status: "running", result: null, progress: [] });
      const ended = checkRun({ status: "succeeded" });
      const live = () => screen.queryByRole("region", { name: "Check ao vivo" });
      const { rerender, unmount } = render(<LiveCheck run={running} runs={[running]} />);
      rerender(<LiveCheck run={ended} runs={[ended]} />);
      expect(live()).toHaveTextContent("Check passou");
      act(() => { vi.advanceTimersByTime(1000); });
      expect(live()).toBeNull();
      // Escolher outro check enquanto este roda não conta como fim.
      rerender(<LiveCheck run={running} runs={[running]} />);
      const other = checkRun({ id: 2 });
      rerender(<LiveCheck run={other} runs={[running, other]} />);
      expect(live()).toBeNull();
      unmount();
      render(<LiveCheck run={ended} runs={[ended]} />);
      expect(live()).toBeNull();
    } finally { vi.useRealTimers(); }
  });
});

describe("tempo e iniciais", () => {
  beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date("2026-12-15T12:00:00Z")); });
  afterEach(() => { vi.useRealTimers(); });
  it("lê de relance", () => {
    const at = (iso: string) => timeAgo(iso);
    expect([at("2026-12-15T11:59:40Z"), at("2026-12-15T11:48:00Z"), at("2026-12-15T09:00:00Z"), at("2026-12-14T09:00:00Z"), at("2026-12-10T12:00:00Z"), timeAgo(null)])
      .toEqual(["agora", "há 12 min", "há 3 h", "ontem", "há 5 dias", "—"]);
    expect([initialsOf("dev-ana"), initialsOf("dba-yuri-feital"), initialsOf("x")]).toEqual(["AN", "YF", "X"]);
  });
});

describe("foto do GitHub", () => {
  it("mostra a foto pelo id e cai nas iniciais se ela não carrega ou se não há conta", () => {
    const { container, rerender } = render(<GitHubAvatar id={1001} login="dev-ana" />);
    const img = container.querySelector("img")!;
    expect(img).toHaveAttribute("src", "https://avatars.githubusercontent.com/u/1001?s=56");
    fireEvent.error(img);
    expect(container).toHaveTextContent("AN");
    rerender(<GitHubAvatar id={1002} login="dba-bia" />);
    expect(container.querySelector("img")).toBeInTheDocument();
    rerender(<GitHubAvatar id={-1} login="admin" />);
    expect(container.querySelector("img")).toBeNull();
  });
});
