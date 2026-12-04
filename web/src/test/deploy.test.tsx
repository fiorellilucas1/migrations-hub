import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, applied, BIA, deployment, detail, DEV_USERS, fakeApi, pending, TARGETS } from "./fakeApi";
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
    expect(screen.getByText("Histórico de deploys")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Deploy" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Reverter v/ })).not.toBeInTheDocument();
    expect(screen.queryByText("Emergência: desfazer agora neste banco")).not.toBeInTheDocument();
  });
});

describe("deploy, reverter e emergência (linha do tempo)", () => {
  it("clicar numa pendente escolhe o alvo; o cartão diz de onde para onde e o deploy manda o banco e a versão", async () => {
    const calls = fakeApi([...base(BIA), ...target1(),
      { method: "POST", path: "/deployments", status: 202,
        body: { items: [deployment({ id: 60, version_number: 3, status: "queued", log: null })] } }]);
    renderAt("/databases/1");
    const card = await screen.findByRole("region", { name: "Deploy" });
    expect(card.querySelector(".from-to")).toHaveTextContent("v2→v4");
    expect(within(card).getByRole("button", { name: "Segure para aplicar v3 e v4" })).toBeInTheDocument();
    expect(within(card).getByText(code("CREATE TABLE iam.v4 (id int);"))).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Aplicar até a v3" }));
    expect(screen.getByRole("button", { name: "Aplicar até a v3" })).toHaveAttribute("aria-pressed", "true");
    expect(within(card).queryByText(code("CREATE TABLE iam.v4 (id int);"))).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Aplicar até a v4" })).toHaveTextContent("fica pendente");
    await hold(within(card).getByRole("button", { name: "Segure para aplicar v3" }));
    expect(await screen.findByText("1 versão(ões) na fila: v3.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ target_database_id: 1, to_version: 3 });
  });

  it("versão fora da ordem: mostra o motivo; o DBA fura a ordem com motivo, quem não é DBA não", async () => {
    const travada = [pending(3), pending(4, undefined, "espera dev: falta em clientea/dev")];
    const calls = fakeApi([...base(BIA), ...target1({ pending: travada }),
      { method: "POST", path: "/deployments", status: 202,
        body: { items: [deployment({ id: 61, version_number: 3, status: "queued", log: null })] } }]);
    renderAt("/databases/1");
    const card = await screen.findByRole("region", { name: "Deploy" });
    expect(screen.getByRole("button", { name: "Aplicar até a v4" })).toHaveTextContent("⏸ espera dev: falta em clientea/dev");
    expect(within(card).getByLabelText("Fora da ordem")).toHaveTextContent("v4: espera dev: falta em clientea/dev");
    expect(within(card).queryByRole("button", { name: /^Segure para aplicar/ })).not.toBeInTheDocument();
    const furar = within(card).getByRole("button", { name: "Segure para furar a ordem e aplicar v3 e v4" });
    expect(furar).toBeDisabled();
    await userEvent.type(within(card).getByLabelText("Motivo para furar a ordem"), "hotfix do pagamento");
    await hold(furar);
    expect(calls.find((c) => c.method === "POST")!.body).toEqual(
      { target_database_id: 1, to_version: 4, override_reason: "hotfix do pagamento" });
    // sem a v4 no alvo, nada travado: o deploy normal volta
    await userEvent.click(screen.getByRole("button", { name: "Aplicar até a v3" }));
    expect(within(card).getByRole("button", { name: "Segure para aplicar v3" })).toBeInTheDocument();
  });

  it("um 409 da API aparece como mensagem", async () => {
    fakeApi([...base(BIA), ...target1(),
      { method: "POST", path: "/deployments", status: 409,
        body: { type: "about:blank", title: "Conflito", status: 409, detail: "Versões ainda não aplicadas no dev de clientea: 4. Aplique em dev primeiro." } }]);
    renderAt("/databases/1");
    await hold(await screen.findByRole("button", { name: "Segure para aplicar v3 e v4" }));
    expect(await screen.findByText(/Aplique em dev primeiro/)).toBeInTheDocument();
  });

  it("reverter pede confirmação, cria a requisição de reversão e abre ela", async () => {
    const calls = fakeApi([...base(BIA), ...target1(),
      { method: "POST", path: "/versions/2/revert", status: 201, body: detail({ id: 31, title: "Reverte v2: Versão 2" }) },
      { path: "/requests/31", body: detail({ id: 31, title: "Reverte v2: Versão 2" }) }]);
    renderAt("/databases/1");
    await userEvent.click(await screen.findByRole("button", { name: "Reverter v2" }));
    expect(calls.some((c) => c.path === "/versions/2/revert")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Criar" }));
    expect(await screen.findByRole("heading", { name: /#31 Reverte v2/ })).toBeInTheDocument();
  });

  it("versão já revertida ou com reversão aberta não oferece reverter de novo", async () => {
    fakeApi([...base(BIA), ...target1({ applied: [applied(2, { reverted_by: 5 }), applied(1, { revert_request_id: 40 })] })]);
    renderAt("/databases/1");
    expect(await screen.findByText("revertida pela v5")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "reversão #40" })).toHaveAttribute("href", "/requests/40");
    expect(screen.queryByRole("button", { name: /Reverter v/ })).not.toBeInTheDocument();
  });

  it("emergência desfaz só a versão mais recente, segurando o botão vermelho", async () => {
    const calls = fakeApi([...base(BIA), ...target1({ applied: [applied(3), applied(2), applied(1)] }),
      { method: "POST", path: "/target-databases/1/rollback", status: 202,
        body: { items: [deployment({ id: 61, kind: "rollback", version_number: 3, status: "queued", log: null })] } }]);
    renderAt("/databases/1");
    await userEvent.click(await screen.findByText("Emergência: desfazer agora neste banco"));
    const btn = screen.getByRole("button", { name: "Desfazer a v3 agora" });
    expect(btn).toHaveClass("danger");
    await hold(btn);
    expect(await screen.findByText("1 rollback(s) na fila: v3.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ to_version: 2 });
  });

  it("o histórico fica fechado e mostra tipo, status e o log ao clicar", async () => {
    fakeApi([...base(BIA), ...target1({ history: [
      deployment({ id: 71, kind: "rollback", version_number: 2, status: "canceled", log: "Não rodou: o rollback da versão 3 falhou antes (deploy #70)." }),
      deployment({ id: 70, kind: "rollback", version_number: 3, status: "failed", log: "ERROR: relation iam.nao_existe does not exist" }),
    ] })]);
    renderAt("/databases/1");
    await userEvent.click(await screen.findByText("Histórico de deploys"));
    const failed = screen.getByText("#70").closest("details")!;
    expect(within(failed).getByText("falhou")).toBeInTheDocument();
    expect(within(failed).getByText("rollback")).toBeInTheDocument();
    await userEvent.click(within(failed).getByText("#70"));
    expect(failed).toHaveAttribute("open");
    expect(within(failed).getByText(/nao_existe/)).toBeInTheDocument();
    expect(within(screen.getByText("#71").closest("details")!).getByText("cancelado")).toBeInTheDocument();
  });
});
