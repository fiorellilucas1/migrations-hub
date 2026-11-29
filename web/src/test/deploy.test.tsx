import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, applied, BIA, deployment, DEV_USERS, fakeApi, pending, TARGETS, version } from "./fakeApi";
import { hold } from "./hold";
import { renderAt } from "./render";

/** Bloco de código pelo texto inteiro (o SQL colorido vem quebrado em vários spans). */
const code = (text: string) => (_: string, el: Element | null) => el?.tagName === "PRE" && el.textContent === text;

const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/dev-users", body: DEV_USERS },
];

/** Rotas do detalhe do banco 1 (clientea/dev): versão 2 aplicada, 3 e 4 pendentes. */
const target1 = (over: { history?: unknown[]; applied?: unknown[]; pending?: unknown[] } = {}) => [
  { path: "/target-databases", body: { items: TARGETS } },
  { path: "/target-databases/1/applied-migrations", body: { items: over.applied ?? [applied(2), applied(1)] } },
  { path: "/target-databases/1/pending", body: { items: over.pending ?? [pending(3), pending(4)] } },
  { path: /^\/deployments\?target_database_id=1/, body: { items: over.history ?? [deployment()], next_cursor: null } },
];

describe("versões", () => {
  it("lista da maior para a menor, filtra por escopo e pagina", async () => {
    const calls = fakeApi([...base(ANA),
      { path: /^\/versions\?.*cursor=2/, body: { items: [version(1)], next_cursor: null } },
      { path: /^\/versions/, body: { items: [version(3), version(2, { scope: "client:clientea" })], next_cursor: "2" } }]);
    renderAt("/versions");
    expect(await screen.findByRole("link", { name: "#13 Versão 3" })).toHaveAttribute("href", "/requests/13");
    expect(screen.getByText("client:clientea")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Carregar mais" }));
    expect(await screen.findByRole("link", { name: "#11 Versão 1" })).toBeInTheDocument();
    await userEvent.type(screen.getByRole("textbox", { name: "Filtrar por escopo" }), "core");
    await waitFor(() => expect(calls.at(-1)?.path).toBe("/versions?scope=core&limit=25"));
  });
});

describe("bancos de destino", () => {
  it("mostra versão atual e pendentes, com link para o detalhe", async () => {
    fakeApi([...base(ANA), { path: "/target-databases", body: { items: TARGETS } }]);
    renderAt("/databases");
    expect(await screen.findByRole("link", { name: "clientea/dev" })).toHaveAttribute("href", "/databases/1");
    const prod = screen.getByRole("link", { name: "clientea/prod" }).closest("tr")!;
    expect(within(prod).getByText("nenhuma")).toBeInTheDocument();
    expect(within(prod).getByText("3")).toBeInTheDocument();
  });

  it("quem é dev vê o banco e o histórico, mas não os botões", async () => {
    fakeApi([...base(ANA), ...target1()]);
    renderAt("/databases/1");
    await screen.findByRole("heading", { name: "clientea/dev" });
    expect(screen.getByRole("heading", { name: "Histórico" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Fazer deploy" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Voltar até/ })).not.toBeInTheDocument();
  });
});

describe("deploy e rollback", () => {
  it("a prévia mostra o SQL até a versão escolhida e o deploy manda o banco e a versão", async () => {
    const calls = fakeApi([...base(BIA), ...target1(),
      { method: "POST", path: "/deployments", status: 202,
        body: { items: [deployment({ id: 60, version_number: 3, status: "queued", log: null })] } }]);
    renderAt("/databases/1");
    expect(await screen.findByRole("button", { name: "Fazer deploy" })).toBeInTheDocument();
    expect(screen.getByText(/Até a versão 4: roda v3, v4/)).toBeInTheDocument();
    expect(screen.getByText(code("CREATE TABLE iam.v4 (id int);"))).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Aplicar até a versão" }), "3");
    expect(screen.queryByText(code("CREATE TABLE iam.v4 (id int);"))).not.toBeInTheDocument();
    expect(screen.getByText(code("CREATE TABLE iam.v3 (id int);"))).toBeInTheDocument();
    expect(screen.getByText(/Até a versão 3: roda v3,? uma por vez/)).toBeInTheDocument();
    await hold(screen.getByRole("button", { name: "Fazer deploy" }));
    expect(await screen.findByText("1 versão(ões) na fila: 3.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ target_database_id: 1, to_version: 3 });
  });

  it("um 409 da API aparece como mensagem", async () => {
    fakeApi([...base(BIA), ...target1(),
      { method: "POST", path: "/deployments", status: 409,
        body: { type: "about:blank", title: "Conflito", status: 409, detail: "Versões ainda não aplicadas no dev de clientea: 4. Aplique em dev primeiro." } }]);
    renderAt("/databases/1");
    await hold(await screen.findByRole("button", { name: "Fazer deploy" }));
    expect(await screen.findByText(/Aplique em dev primeiro/)).toBeInTheDocument();
  });

  it("o rollback mostra o que vai desfazer e manda a versão escolhida", async () => {
    const calls = fakeApi([...base(BIA), ...target1({ applied: [applied(3), applied(2), applied(1)] }),
      { method: "POST", path: "/target-databases/1/rollback", status: 202,
        body: { items: [deployment({ id: 61, kind: "rollback", version_number: 3, status: "queued", log: null })] } }]);
    renderAt("/databases/1");
    expect(await screen.findByText(/Vai desfazer, nesta ordem: 3\./)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Voltar até a versão" }), "0");
    expect(screen.getByText(/Vai desfazer, nesta ordem: 3, 2, 1\./)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByRole("combobox", { name: "Voltar até a versão" }), "2");
    const back = screen.getByRole("button", { name: "Voltar até a versão 2" });
    expect(back).toHaveClass("danger");
    await hold(back);
    expect(await screen.findByText("1 rollback(s) na fila: 3.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ to_version: 2 });
  });

  it("o histórico mostra tipo e status, e o log abre ao clicar", async () => {
    fakeApi([...base(BIA), ...target1({ history: [
      deployment({ id: 71, kind: "rollback", version_number: 2, status: "canceled", log: "Não rodou: o rollback da versão 3 falhou antes (deploy #70)." }),
      deployment({ id: 70, kind: "rollback", version_number: 3, status: "failed", log: "ERROR: relation iam.nao_existe does not exist" }),
    ] })]);
    renderAt("/databases/1");
    const failed = (await screen.findByText("#70")).closest("details")!;
    expect(within(failed).getByText("falhou")).toBeInTheDocument();
    expect(within(failed).getByText("rollback")).toBeInTheDocument();
    expect(failed).not.toHaveAttribute("open");
    await userEvent.click(within(failed).getByText("#70"));
    expect(failed).toHaveAttribute("open");
    expect(within(failed).getByText(/nao_existe/)).toBeInTheDocument();
    expect(within(screen.getByText("#71").closest("details")!).getByText("cancelado")).toBeInTheDocument();
  });
});
