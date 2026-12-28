import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { agentCommand, envJdbc, envUrl } from "../pages/LocalEnvs";
import type { Local, LocalEnv } from "../types";
import { ANA, fakeApi, NOW, type Route } from "./fakeApi";
import { renderAt } from "./render";

const env = (over: Partial<LocalEnv> = {}): LocalEnv => ({
  id: 1, name: "flamengo-local-stg", scope: "flamengo", mirrors: "stg", status: "running", port: 15200, database: "flamengo-local-stg",
  version: "42.8", target_version: "42.8", behind: 0, steps: [], note: null, error: null, has_log: false, created_at: NOW, ...over,
});
const agent = (over: Partial<Local["agent"]> = {}): Local["agent"] => ({ connected: true, last_seen_at: NOW, docker_version: "29.1.3", ...over });
const OPTIONS = { items: [
  { scope: "whitelabel", versions: [{ mirrors: "latest", version: "43.0" }] },
  { scope: "flamengo", versions: [{ mirrors: "latest", version: "43.9" }, { mirrors: "stg", version: "42.8" }] },
] };
const KEY = { key: "hublocal_abc", image: "ghcr.io/fiorellilucas1/hub-agente:latest", hub_url: "https://hub.test" };

function open(local: Local, more: Route[] = []) {
  const calls = fakeApi([{ path: "/me", body: ANA }, { path: "/local", body: local }, { path: "/local/options", body: OPTIONS }, ...more,
    { path: /^\/local\/preview/, body: { baseline_at: NOW, applied: [], missing: [], changes: null } }]);
  renderAt("/local");
  return calls;
}
const row = async (name = "flamengo-local-stg") => within(await screen.findByRole("listitem", { name }));

afterEach(() => vi.restoreAllMocks());

describe("Ambientes locais", () => {
  it("sem PC conectado, gera o comando já com a chave", async () => {
    open({ agent: agent({ connected: false, last_seen_at: null }), envs: [] }, [{ method: "POST", path: "/local/key", status: 201, body: KEY }]);
    fireEvent.click(await screen.findByRole("button", { name: "Gerar o comando" }));
    expect(await screen.findByText(/^docker run -d --name hub-agente/)).toHaveTextContent("-e HUB_URL=https://hub.test -e HUB_TOKEN=hublocal_abc ghcr.io/fiorellilucas1/hub-agente:latest");
    expect(screen.getByText(/^docker run/)).toHaveTextContent("--pull always");
    expect(screen.getByText(/Aguardando o agente/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Criar container" })).toBeNull();
  });

  it("cria no escopo e na versão escolhidos", async () => {
    const calls = open({ agent: agent(), envs: [] }, [{ method: "POST", path: "/local/envs", status: 202, body: env({ status: "creating" }) }]);
    await screen.findByRole("option", { name: "flamengo" });
    fireEvent.change(screen.getByLabelText("Escopo"), { target: { value: "flamengo" } });
    fireEvent.change(screen.getByLabelText("Versão"), { target: { value: "stg" } });
    fireEvent.click(screen.getByRole("button", { name: "Criar container" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ scope: "flamengo", mirrors: "stg" }));
  });

  it("mostra os passos da criação e deixa cancelar", async () => {
    const calls = open({ agent: agent(), envs: [env({ status: "creating", version: "41.5", steps: [
      { name: "postgres", status: "passed", detail: null }, { name: "versions", status: "running", detail: "WL 41, 5 de 12" }] })] },
      [{ method: "DELETE", path: "/local/envs/1", status: 202, body: env({ status: "removing" }) }]);
    const r = await row();
    expect(r.getByText("Aplicar as versões até 42.8")).toBeInTheDocument();
    expect(r.getByText("WL 41, 5 de 12")).toBeInTheDocument();
    fireEvent.click(r.getByRole("button", { name: "Cancelar" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });

  it("na falha, mostra o erro, o log e tenta de novo", async () => {
    const calls = open({ agent: agent(), envs: [env({ status: "failed", version: "42.6", error: "ERROR: boom", has_log: true,
      steps: [{ name: "versions", status: "failed", detail: "parou em flamengo 7" }] })] },
      [{ path: "/local/envs/1/log", body: { log: "saída do liquibase" } }, { method: "POST", path: "/local/envs/1/retry", status: 202, body: env() }]);
    const r = await row();
    expect(r.getByText("parou antes de 42.8")).toBeInTheDocument();
    expect(r.getByText("ERROR: boom")).toBeInTheDocument();
    fireEvent.click(r.getByRole("button", { name: "Ver o log inteiro" }));
    expect(await r.findByText("saída do liquibase")).toBeInTheDocument();
    fireEvent.click(r.getByRole("button", { name: "Tentar de novo" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/local/envs/1/retry")).toBe(true));
  });

  it("com o agente desconectado, trava tudo e diz como religar", async () => {
    open({ agent: agent({ connected: false }), envs: [env()] });
    expect(await screen.findByText("Agente desconectado")).toBeInTheDocument();
    const r = await row();
    expect(r.getByText("estava rodando")).toBeInTheDocument();
    for (const name of ["Parar", "Apagar"]) expect(r.getByRole("button", { name })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Criar container" })).toBeDisabled();
  });

  const V = (n: number, scope = "whitelabel") => ({ migration_id: n, label: scope === "whitelabel" ? `WL ${n}` : `${scope} ${n}`, scope, title: `Mudança ${n}`, request_id: 400 + n });

  it("abre o container: o que falta, o que já entrou, e aplica", async () => {
    const calls = open({ agent: agent(), envs: [env({ behind: 2 })] }, [
      { path: "/local/envs/1/versions", body: { baseline_at: NOW, applied: [V(41), V(42)], missing: [V(43), V(8, "flamengo")], changes: null } },
      { method: "POST", path: "/local/envs/1/update", status: 202, body: env({ status: "updating" }) }]);
    const r = await row();
    fireEvent.click(r.getByRole("button", { name: "flamengo-local-stg" }));
    const todo = within(await r.findByRole("list", { name: "Versões que faltam" }));
    expect(todo.getAllByRole("listitem").map((li) => li.textContent)).toEqual(["WL 43Mudança 43#443", "flamengo 8Mudança 8#408"]);
    expect(within(r.getByRole("list", { name: "Versões no container" })).getAllByRole("listitem")[0]).toHaveTextContent("WL 42");
    expect(todo.getByRole("link", { name: "Requisição 443" })).toHaveAttribute("href", "/requests/443");
    fireEvent.click(r.getByRole("button", { name: "Aplicar as 2" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/local/envs/1/update")).toBe(true));
  });

  it("antes de criar, mostra o que vai entrar", async () => {
    const calls = open({ agent: agent(), envs: [] }, [{ path: /^\/local\/preview/, body: { baseline_at: NOW, applied: [], missing: [V(1), V(2)], changes: null } }]);
    expect(await screen.findByText("Vai entrar: a v0 do whitelabel e 2 versões")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Escopo"), { target: { value: "flamengo" } });
    fireEvent.change(screen.getByLabelText("Versão"), { target: { value: "stg" } });
    await waitFor(() => expect(calls.some((c) => c.path === "/local/preview?scope=flamengo&mirrors=stg")).toBe(true));
  });

  const CHANGES = { checked_at: NOW, objects: ["iam.member"], sql: "ALTER TABLE iam.member ADD COLUMN apelido text;",
    rollback_sql: "ALTER TABLE iam.member DROP COLUMN apelido;", unsupported: [] };
  const contents = (changes: unknown) => ({ path: "/local/envs/1/versions", body: { baseline_at: NOW, applied: [V(41)], missing: [], changes } });
  const openRow = async () => { const r = await row(); fireEvent.click(r.getByRole("button", { name: "flamengo-local-stg" })); return r; };

  it("procura o que mudou na mão", async () => {
    const calls = open({ agent: agent(), envs: [env()] }, [contents(null), { method: "POST", path: "/local/envs/1/check", status: 202, body: env({ status: "checking" }) }]);
    fireEvent.click(await (await openRow()).findByRole("button", { name: "Procurar mudanças" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/local/envs/1/check")).toBe(true));
  });

  it("a mudança feita na mão vira requisição já preenchida, sem mexer no rascunho", async () => {
    const calls = open({ agent: agent(), envs: [env()] }, [contents(CHANGES), { method: "POST", path: "/requests/preview", body: { errors: [], warnings: [] } }]);
    fireEvent.click(await (await openRow()).findByRole("button", { name: "Virar requisição" }));
    expect(await screen.findByRole("heading", { name: "Nova requisição" })).toBeInTheDocument();
    expect(await screen.findByDisplayValue("Muda iam.member")).toBeInTheDocument();
    await waitFor(() => expect(calls.find((c) => c.path === "/requests/preview")?.body).toMatchObject({
      mode: "sql", scope: "flamengo", input: { sql: CHANGES.sql, rollback_sql: CHANGES.rollback_sql } }));
    expect(Object.keys(localStorage).filter((k) => /draft|rascunho/.test(k))).toEqual([]);
  });

  it("avisa quando a versão já estava no banco", async () => {
    open({ agent: agent(), envs: [env({ note: "WL 3 já estava no banco, então foi marcada como aplicada, sem rodar." })] });
    expect((await row()).getByText(/WL 3 já estava no banco/)).toBeInTheDocument();
  });

  it("recriar do zero pede confirmação", async () => {
    const calls = open({ agent: agent(), envs: [env()] }, [contents(null), { method: "POST", path: "/local/envs/1/recreate", status: 202, body: env({ status: "recreating" }) }]);
    vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const b = await (await openRow()).findByRole("button", { name: "Recriar do zero" });
    fireEvent.click(b);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.click(b);
    await waitFor(() => expect(calls.some((c) => c.path === "/local/envs/1/recreate")).toBe(true));
  });

  it("só apaga depois de confirmar", async () => {
    const calls = open({ agent: agent(), envs: [env({ behind: 2 })] }, [{ method: "DELETE", path: "/local/envs/1", status: 202, body: env() }]);
    const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
    const r = await row();
    expect(r.getByText("faltam 2")).toBeInTheDocument();
    fireEvent.click(r.getByRole("button", { name: "Apagar" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    fireEvent.click(r.getByRole("button", { name: "Apagar" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(confirm).toHaveBeenCalledTimes(2);
  });

  it("mostra a recusa do hub", async () => {
    open({ agent: agent(), envs: [env()] }, [{ method: "POST", path: "/local/envs/1/stop", status: 409, body: { title: "Conflito", status: 409, detail: "mudou de estado" } }]);
    fireEvent.click((await row()).getByRole("button", { name: "Parar" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("mudou de estado");
  });

  it("monta a URL e o comando conforme onde o hub está", () => {
    expect(envUrl(env())).toBe("postgresql://postgres:postgres@127.0.0.1:15200/flamengo-local-stg");
    expect(envJdbc(env())).toBe("jdbc:postgresql://127.0.0.1:15200/flamengo-local-stg?user=postgres&password=postgres");
    const local = { ...KEY, hub_url: null };
    expect(agentCommand(local, "http://localhost:8080", true)).toContain("--network host");
    expect(agentCommand(local, "http://localhost:8080", false)).toContain("HUB_URL=http://host.docker.internal:8080 ");
    expect(agentCommand(KEY, "http://localhost:8080", true)).not.toContain("--network");
  });
});
