import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { HouseRule, LintRules } from "../types";
import { BIA, fakeApi } from "./fakeApi";
import { renderAt } from "./render";

const NOW = "2026-12-15T12:00:00Z";
const house = (o: Partial<HouseRule> = {}): HouseRule => ({ key: "casa-tabela", name: "Tabela em snake_case", target: "table", kind: "name",
  params: null, pattern: "[a-z][a-z0-9_]*", message: "", level: "off", updated_at: NOW, updated_by_login: null, ...o });
const builtin = (o: Partial<LintRules["builtin"][number]> = {}) => ({ key: "renaming-table", group: "Quebra de compatibilidade",
  title: "Renomear tabela", level: "warning" as const, default_level: "warning" as const, levels: ["off", "warning", "error"] as LintRules["builtin"][number]["levels"],
  updated_at: null, updated_by_login: null, ...o });
const RULES: LintRules = {
  house: [house(), house({ key: "casa-fk", name: "Nome da FK", target: "foreign_key", pattern: "fk_{tabela}_.+" })],
  builtin: [builtin(), builtin({ key: "irreversible", group: "Apagar objetos e dados", title: "DROP e TRUNCATE", levels: ["warning", "error"] })],
};
const base = [
  { path: "/me", body: { ...BIA, can_manage_users: true } },
  { path: "/auth/config", body: { mode: "github", org: "org-x" } },
  { path: /^\/requests/, body: { items: [], next_cursor: null } },
  { path: "/lint/rules", body: RULES },
];
const level = (rule: string, name: string) => within(screen.getByRole("group", { name: `Nível de ${rule}` })).getByRole("button", { name });
afterEach(() => { window.history.replaceState(null, "", "/"); });

async function open() {
  window.history.replaceState(null, "", "/gestao#linter");
  renderAt("/gestao#linter");
  await screen.findByText("Tabela em snake_case");
}

describe("Gestão > Linter", () => {
  it("acumula os níveis das duas subabas e salva num PATCH", async () => {
    const calls = fakeApi([...base, { method: "PATCH", path: "/lint/rules", body: RULES }]);
    await open();
    await userEvent.click(level("Tabela em snake_case", "Erro"));
    await userEvent.click(screen.getByRole("button", { name: "Proteções prontas" }));
    await userEvent.click(screen.getByRole("switch", { name: "Renomear tabela (renaming-table)" }));
    expect(screen.queryByRole("group", { name: "Nível de renaming-table" })).not.toBeInTheDocument();   // desligada: só a chave
    await userEvent.click(screen.getByRole("button", { name: /^Apagar objetos e dados/ }));
    expect(screen.getByRole("switch", { name: /irreversible/ })).toBeDisabled();
    expect(screen.queryByText("Renomear tabela")).not.toBeInTheDocument();
    expect(screen.getByText("2 níveis não salvos")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Salvar alterações" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ changes: [
      { key: "casa-tabela", level: "error" }, { key: "renaming-table", level: "off" }] }));
    expect(await screen.findByText(/Níveis salvos/)).toBeInTheDocument();
  });

  it("separa as regras por objeto", async () => {
    fakeApi(base);
    await open();
    await userEvent.click(screen.getByRole("button", { name: /^Constraint/ }));
    expect(screen.getByText("Nome da FK")).toBeInTheDocument();
    expect(screen.queryByText("Tabela em snake_case")).not.toBeInTheDocument();
    expect(screen.getByText("fk_{tabela}_.+")).toBeInTheDocument();   // de expressão: mostra qual
  });

  it("monta uma regra passo a passo, sem código", async () => {
    const example = { method: "POST", path: "/lint/example", body: { name: "Toda tabela precisa ter as colunas a e b", ok: "SQL BOM", bad: "SQL RUIM", why: "falta a coluna b" } };
    const calls = fakeApi([...base, example, { method: "POST", path: "/lint/house-rules", status: 201,
      body: house({ key: "casa-cols", name: "Toda tabela precisa ter a coluna x", kind: "columns", params: { columns: ["x"] }, pattern: "" }) }]);
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Nova regra" }));
    expect(screen.getByRole("button", { name: "Precisa ter as colunas" })).toHaveAttribute("aria-pressed", "true");
    expect(await screen.findByText("SQL RUIM")).toBeInTheDocument();
    expect(screen.getByText("falta a coluna b")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "+ created_by" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Adicionar em Precisa ter as colunas" }), "Tenant_ID{Enter}");
    await userEvent.click(screen.getByRole("button", { name: "Tirar created_at" }));
    await userEvent.click(screen.getByRole("button", { name: "Precisa ter chave primária" }));   // olhar outra e voltar não apaga
    await userEvent.click(screen.getByRole("button", { name: "Precisa ter as colunas" }));
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Quando acusar" }), "error");
    await userEvent.click(screen.getByRole("button", { name: "Salvar regra" }));
    expect(await screen.findByText(/Regra “Toda tabela precisa ter a coluna x” salva/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/lint/house-rules")?.body).toEqual({ target: "table", kind: "columns",
      params: { columns: ["created_by", "tenant_id"] }, level: "error", message: "" });
  });

  it("não salva regra incompleta e diz o que falta", async () => {
    fakeApi([...base, { method: "POST", path: "/lint/example", status: 400, body: { detail: "Escolha ao menos uma coluna, em minúsculas." } }]);
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Nova regra" }));
    expect(await screen.findByText("Escolha ao menos uma coluna, em minúsculas.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Salvar regra" })).toBeDisabled();
  });

  it("deixa escrever uma expressão quando a tela não cobre", async () => {
    const calls = fakeApi([...base,
      { method: "POST", path: "/lint/example", body: { name: "x", ok: null, bad: null, why: null } },
      { method: "POST", path: "/lint/test", body: { matched: 1, findings: [{ rule: "casa-teste", level: "warning", message: "Regra (trigger x)", statement: "" }] } },
      { method: "POST", path: "/lint/house-rules", status: 201, body: house({ key: "casa-trg", name: "Trigger", target: "trigger" }) },
    ]);
    await open();
    await userEvent.click(screen.getByRole("button", { name: /^Trigger/ }));
    await userEvent.click(screen.getByRole("button", { name: "Nova regra" }));
    await userEvent.click(screen.getByRole("button", { name: "Escrever uma expressão" }));
    expect(screen.getByRole("combobox", { name: "Objeto" })).toHaveValue("trigger");
    await userEvent.type(screen.getByRole("textbox", { name: "Nome da regra" }), "Trigger");
    await userEvent.type(screen.getByRole("textbox", { name: /^Padrão/ }), "trg_{{tabela}_.+");
    expect(await screen.findByText("Aviso: Regra (trigger x)")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Salvar regra" }));
    expect(await screen.findByText(/Regra “Trigger” salva/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/lint/house-rules")?.body).toEqual({ name: "Trigger", target: "trigger", kind: "name",
      pattern: "trg_{tabela}_.+", message: "", level: "warning" });
  });

  it("pergunta antes de sair do editor com mudança", async () => {
    fakeApi(base);
    await open();
    await userEvent.click(screen.getByRole("button", { name: "Editar Tabela em snake_case" }));
    await userEvent.type(screen.getByRole("textbox", { name: "Nome da regra" }), "!");
    const ask = vi.spyOn(window, "confirm").mockReturnValue(false);
    await userEvent.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(ask).toHaveBeenCalled();
    expect(screen.getByRole("heading", { name: "Editar expressão" })).toBeInTheDocument();
    ask.mockRestore();
  });
});
