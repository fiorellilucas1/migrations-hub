import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { followsStandards, suggestName, templates, type Standard } from "../standards";
import type { GuidedOp, StandardsReview } from "../types";
import { ANA, DEV_USERS, fakeApi, SCHEMA_ROUTE } from "./fakeApi";
import { renderAt } from "./render";

const rule = (o: Partial<Standard> = {}): Standard => ({ key: "casa-indice", name: "Nome do índice", target: "index", kind: "name",
  pattern: "(ix|uq)_{tabela}_[a-z0-9_]+", message: "Use ix_, a tabela e as colunas.", level: "warning", checked: 0, hint: null, later: false, ...o });
const index = (o: object = {}) => ({ type: "create_index", table: "iam.member", columns: ["name"], name: "", unique: false, ...o }) as GuidedOp;

describe("nome no padrão do time", () => {
  it("lê os padrões simples e desiste dos outros", () => {
    expect(templates("(ix|uq)_{tabela}_[a-z0-9_]+")).toEqual(["ix_{tabela}_\0", "uq_{tabela}_\0"]);
    expect(templates("pk_{tabela}|{tabela}_pkey")).toEqual(["pk_{tabela}", "{tabela}_pkey"]);
    expect(templates("[a-z][a-z0-9_]*")).toEqual(["\0"]);
    for (const p of ["(a+)+b", "(?!x)a", "ix_\\d+", "(ix", "ix_)", "a?", ".+.+.+.+.+x"]) expect(templates(p)).toBeNull();
  });

  it("mantém a sugestão do hub quando serve e troca quando não serve", () => {
    expect(suggestName(index(), [rule()])).toBe("ix_member_name");
    expect(suggestName(index({ unique: true }), [])).toBe("ux_member_name");
    expect(suggestName(index({ unique: true }), [rule()])).toBe("uq_member_name");
    expect(suggestName(index(), [rule({ pattern: "idx_{tabela}__.+" })])).toBe("idx_member__name");
    expect(suggestName(index(), [rule({ pattern: "(?=i)ix_.+" })])).toBe("ix_member_name");   // padrão que não dá para ler
    expect(followsStandards(index(), "x", [rule({ pattern: "(?=i)ix_.+" })])).toBeNull();
    const fk = { type: "add_foreign_key", table: "iam.member_login", columns: ["member_id"], references_table: "iam.member", references_columns: ["id"], name: "" } as GuidedOp;
    expect(suggestName(fk, [rule({ target: "foreign_key", pattern: "fk_{tabela}_[a-z_]+_id" })])).toBe("fk_member_login_member_id");   // a tabela não serve; a coluna serve
    expect(suggestName(fk, [rule({ target: "foreign_key", pattern: "{tabela}_.+_fk" })])).toBe("member_login_member_fk");
  });
});

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }, SCHEMA_ROUTE,
  { method: "POST", path: "/requests/preview", body: { file: { file_path: "x", content: "x" }, errors: [] } }];
const review = (o: Partial<StandardsReview> = {}) => ({ method: "POST", path: "/lint/review",
  body: { rules: [rule({ checked: 1 })], findings: [], error: null, ...o } as unknown });

async function openIndex() {
  renderAt("/requests/new");
  const browser = await screen.findByRole("region", { name: "Schema do escopo" });
  await userEvent.click(within(browser).getByRole("button", { name: "member" }));
  await userEvent.click(within(browser).getByRole("button", { name: "+ Índice" }));
  await userEvent.click(within(browser).getByRole("checkbox", { name: "name" }));
  return browser;
}

describe("padrões do time na nova requisição", () => {
  it("guiado: nome pronto, aviso na operação e correção num clique", async () => {
    const route = review();
    const calls = fakeApi([...base, route]);
    const browser = await openIndex();
    await waitFor(() => expect(calls.some((c) => c.path === "/lint/review")).toBe(true));
    expect(within(browser).getByText("ix_member_name")).toBeInTheDocument();

    await userEvent.click(within(browser).getByRole("button", { name: "Mudar nome" }));
    const input = within(browser).getByLabelText("Nome da operação 1");
    expect(input).toHaveValue("ix_member_name");
    await userEvent.clear(input);
    await userEvent.type(input, "idx_x");
    expect(await within(browser).findByText("Fora do padrão do time.")).toBeInTheDocument();

    route.body = { rules: [rule({ checked: 1 })], error: null,
      findings: [{ rule: "casa-indice", level: "warning", message: "Nome do índice (índice idx_x)", index: 0 }] };
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    const list = screen.getByRole("region", { name: "Nesta requisição" });
    expect(await within(list).findByText(/Nome do índice \(índice idx_x\)/)).toBeInTheDocument();
    expect(within(list).getByText("aviso")).toBeInTheDocument();
    expect(screen.queryByText(/nos padrões do time/)).not.toBeInTheDocument();   // já está na operação, não repete embaixo
    expect(screen.getByRole("button", { name: "Criar requisição" })).toBeEnabled();   // avisa, não bloqueia

    await userEvent.click(within(list).getByRole("button", { name: "Usar ix_member_name" }));
    await waitFor(() => expect(calls.filter((c) => c.path === "/lint/review").at(-1)!.body)
      .toMatchObject({ operations: [{ name: "ix_member_name" }] }));
  });

  it("SQL: o painel mostra o que vale para o SQL; Ver todos mostra o resto", async () => {
    const calls = fakeApi([...base, review({
      rules: [rule(), rule({ key: "casa-fn", name: "search_path fixo", target: "function", kind: "require", pattern: "SET search_path", message: "", level: "error", checked: 1 }),
        rule({ key: "casa-cols", name: "Toda tabela precisa ter a coluna x", target: "table", kind: "columns", pattern: "", message: "", checked: 1 })],
      findings: [{ rule: "casa-fn", level: "error", message: "m", index: 0 }, { rule: "casa-cols", level: "warning", message: "Tabela a: falta a coluna x", index: 1 }],
    })]);
    renderAt("/requests/new");
    await userEvent.click(await screen.findByRole("radio", { name: "SQL" }));
    await userEvent.type(screen.getByLabelText("SQL", { selector: "textarea" }), "CREATE FUNCTION f()");
    const panel = await screen.findByRole("region", { name: "Padrões do time" });
    expect(within(panel).getByText("search_path fixo")).toBeInTheDocument();
    expect(within(panel).getByText("Precisa ter: SET search_path")).toBeInTheDocument();
    expect(within(panel).getByText("Tabela a: falta a coluna x")).toBeInTheDocument();   // a montada na tela diz o motivo
    expect(within(panel).queryByText("Nome do índice")).not.toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Ver todos" }));
    expect(within(panel).getByText("Nome do índice")).toBeInTheDocument();
    expect(within(panel).getByRole("img", { name: "Erro" })).toBeInTheDocument();
    expect(screen.queryByText(/nos padrões do time/)).not.toBeInTheDocument();
    await waitFor(() => expect(calls.filter((c) => c.path === "/lint/review").at(-1)!.body).toEqual({ sql: "CREATE FUNCTION f()" }));
  });

  it("nome que nem gera: um erro só, no cartão, e não deixa enviar", async () => {
    fakeApi([...base.slice(0, 3),
      { method: "POST", path: "/requests/preview", body: { file: null, errors: ["operação 1 (create_index): nome do índice 'idxNome' inválido", "escopo inválido"] } },
      review({ findings: [{ rule: "casa-indice", level: "warning", message: "Nome do índice (índice idxNome)", index: 0 }] })]);
    const browser = await openIndex();
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    const list = screen.getByRole("region", { name: "Nesta requisição" });
    expect(await within(list).findByText("nome do índice 'idxNome' inválido")).toBeInTheDocument();
    const box = screen.getByRole("group", { name: "Problemas na requisição" });
    expect(box).toHaveTextContent("escopo inválido");
    expect(box).toHaveTextContent("Corrija a operação 1 para enviar.");
    expect(screen.queryByText(/Nome do índice \(índice/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Dá para enviar/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Criar requisição" })).toBeDisabled();
  });

  it("sem regra ligada, ou se a conferência falha, a tela fica como antes", async () => {
    fakeApi([...base, review({ rules: [] })]);
    const browser = await openIndex();
    await userEvent.click(within(browser).getByRole("button", { name: "Adicionar à requisição" }));
    expect(screen.queryByText(/padrões do time/i)).not.toBeInTheDocument();
  });
});
