import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, applied, BIA, deployment, DEV_USERS, fakeApi, pending, progress, TARGETS } from "./fakeApi";
import { hold } from "./hold";
import { renderAt } from "./render";

const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/dev-users", body: DEV_USERS },
];

/** Rotas do detalhe do banco 1 (clientea/dev): versão 2 aplicada, 3 e 4 pendentes. */
const target1 = (over: { progress?: unknown; history?: unknown[]; applied?: unknown[]; pending?: unknown[] } = {}) => [
  { path: "/target-databases", body: { items: TARGETS } },
  { path: "/target-databases/1/applied-migrations", body: { items: over.applied ?? [applied(2), applied(1)] } },
  { path: "/target-databases/1/pending", body: { items: over.pending ?? [pending(3), pending(4)] } },
  { path: "/target-databases/1/deploy-progress", body: { progress: over.progress ?? null } },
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
    expect(screen.getByText("WL 2")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "O que vai rodar" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /WL 2/ })).not.toBeInTheDocument();
  });
});

/** Uma versão da linha do cliente: "clientea n", depois das whitelabel na ordem, e a WL de que precisa. */
const own = (n: number, order: number, wl: number) => ({ scope: "clientea", version_number: order, migration_id: 200 + n, request_id: 20 + n,
  title: `Do cliente ${n}`, release_id: 200 + n, release_label: `clientea ${n}`, number: n, min_whitelabel: wl });
const card = () => screen.findByRole("region", { name: "O que vai rodar" });
const plan = (c: HTMLElement) => within(c).getAllByRole("listitem").map((li) => li.textContent);
const moved = { method: "POST", path: "/target-databases/1/move", status: 202, body: { items: [deployment({ id: 60, status: "queued", log: null })] } };
const post = (calls: { method: string; body?: unknown }[]) => calls.find((c) => c.method === "POST")?.body;

/** Em 2.1: WL 1, WL 2 e clientea 1 aplicadas; WL 3 e clientea 2 (que precisa dela) pendentes. */
const twoLines = { applied: [applied(2), applied(1, own(1, 3, 2)), applied(1)], pending: [pending(4, undefined, null, { number: 3, release_label: "WL 3" }),
  pending(5, undefined, null, own(2, 5, 3))] };

describe("levar o banco a uma versão", () => {
  it("Deploy, no menu, abre o banco com versão faltando e depois volta no último aberto", async () => {
    localStorage.clear();
    fakeApi([...base(BIA), ...target1(), { path: "/target-databases/2/applied-migrations", body: { items: [] } },
      { path: "/target-databases/2/pending", body: { items: [] } }, { path: "/target-databases/2/deploy-progress", body: { progress: null } },
      { path: /^\/deployments\?target_database_id=2/, body: { items: [], next_cursor: null } }]);
    const { unmount } = renderAt("/deploy");
    expect(await screen.findByRole("heading", { name: "clientea/dev" })).toBeInTheDocument();
    expect(within(screen.getByRole("navigation", { name: "Principal" })).getByRole("link", { name: "Deploy" })).toHaveClass("active");
    await userEvent.click(within(screen.getByRole("group", { name: "Ambiente" })).getByRole("button", { name: "prod" }));
    await screen.findByRole("heading", { name: "clientea/prod" });
    unmount();
    renderAt("/deploy");
    expect(await screen.findByRole("heading", { name: "clientea/prod" })).toBeInTheDocument();
  });

  it("o cliente se escolhe num menu que fecha com Esc e por fora", async () => {
    fakeApi([...base(BIA), { path: "/target-databases", body: { items: [...TARGETS, { ...TARGETS[0], id: 3, client: "outro" }] } }, ...target1()]);
    renderAt("/databases/1");
    const pick = await screen.findByRole("combobox", { name: "Cliente" });
    await userEvent.click(pick);
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["clientea", "outro"]);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
    await userEvent.click(pick);
    await userEvent.click(screen.getByRole("heading", { name: "clientea/dev" }));
    expect(screen.queryByRole("listbox")).not.toBeInTheDocument();
  });


  it("abre propondo tudo que falta; escolher menos muda o destino e o que roda", async () => {
    const calls = fakeApi([...base(BIA), ...target1(), moved]);
    renderAt("/databases/1");
    const c = await card();
    expect(c.querySelector(".from-to")).toHaveTextContent("2.0→4.0");
    expect(within(c).getByRole("link", { name: "#14 Versão 4" })).toHaveAttribute("href", "/requests/14");   // o SQL fica na requisição
    await userEvent.click(screen.getByRole("button", { name: /^WL 3/ }));
    expect(screen.getByRole("button", { name: /^WL 3/ })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: /^WL 4/ })).toHaveTextContent("pendente");
    expect(plan(c)).toEqual(["AplicarWL 3#13 Versão 3"]);
    await hold(within(c).getByRole("button", { name: "Segure para aplicar até 3.0" }));
    expect(post(calls)).toEqual({ whitelabel: 3, client: 0 });
  });

  it("escolher abaixo da atual desfaz, da mais nova para a mais antiga, e avisa dos dados", async () => {
    const calls = fakeApi([...base(BIA), ...target1({ pending: [] }), moved]);
    renderAt("/databases/1");
    const c = await card();
    expect(c).toHaveTextContent("O banco já está nesta versão");
    await userEvent.click(screen.getByRole("button", { name: "Nenhuma versão desta linha" }));
    expect(plan(c)).toEqual(["DesfazerWL 2#12 Versão 2", "DesfazerWL 1#11 Versão 1"]);
    expect(c).toHaveTextContent("Desfazer pode apagar dados");
    const go = within(c).getByRole("button", { name: "Segure para desfazer até 0.0" });
    expect(go).toHaveClass("danger");
    await hold(go);
    expect(post(calls)).toEqual({ whitelabel: 0, client: 0 });
  });

  it("as linhas andam separadas, mas a do cliente leva a WL de que precisa, e descer a WL leva a do cliente", async () => {
    const calls = fakeApi([...base(BIA), ...target1(twoLines), moved]);
    renderAt("/databases/1");
    const c = await card();
    expect(c.querySelector(".from-to strong")).toHaveTextContent("3.2");
    await userEvent.click(screen.getByRole("button", { name: /^WL 2/ }));
    expect(c).toHaveTextContent("O banco já está nesta versão");           // a clientea 2 saiu junto com a WL 3
    await userEvent.click(screen.getByRole("button", { name: /^clientea 2/ }));
    expect(c).toHaveTextContent("A clientea 2 precisa da WL 3, então a WL foi junto.");
    expect(c.querySelector(".from-to strong")).toHaveTextContent("3.2");
    await userEvent.click(screen.getByRole("button", { name: /^WL 1/ }));
    expect(c).toHaveTextContent("então a linha do cliente foi para a 0.");
    expect(plan(c)).toEqual(["Desfazerclientea 1#21 Do cliente 1", "DesfazerWL 2#12 Versão 2"]);
    await hold(within(c).getByRole("button", { name: "Segure para desfazer até 1.0" }));
    expect(post(calls)).toEqual({ whitelabel: 1, client: 0 });
  });

  it("deixar de fora uma versão aprovada antes de outra que fica avisa do risco", async () => {
    fakeApi([...base(BIA), ...target1({ applied: [applied(1)], pending: [pending(2, undefined, null, own(1, 2, 1)), pending(3)].map((v, i) => (i ? { ...v, number: 2, release_label: "WL 2" } : v)) })]);
    renderAt("/databases/1");
    const c = await card();
    expect(c).not.toHaveTextContent("Fora da ordem de aprovação");
    await userEvent.click(screen.getAllByRole("button", { name: "Nenhuma versão desta linha" }).at(-1)!);
    expect(c.querySelector(".from-to strong")).toHaveTextContent("2.0");
    expect(c).toHaveTextContent("clientea 1 fica fora, mas WL 2, aprovada depois, fica no banco.");
  });

  it("o link de uma versão abre com ela como destino, e dá para trocar de banco sem voltar", async () => {
    fakeApi([...base(BIA), ...target1(), { path: "/target-databases/2/applied-migrations", body: { items: [] } },
      { path: "/target-databases/2/pending", body: { items: [pending(3)] } }, { path: "/target-databases/2/deploy-progress", body: { progress: null } },
      { path: /^\/deployments\?target_database_id=2/, body: { items: [], next_cursor: null } }]);
    renderAt("/databases/1?to=WL%203");
    expect(await screen.findByRole("button", { name: /^WL 3/ })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(within(screen.getByRole("group", { name: "Ambiente" })).getByRole("button", { name: "prod" }));
    expect(screen.queryByText("Carregando…")).not.toBeInTheDocument();   // o banco anterior fica até o novo chegar: não pisca
    expect(await screen.findByRole("heading", { name: "clientea/prod" })).toBeInTheDocument();
  });

  it("versão fora da ordem: o DBA fura com motivo, quem não é DBA não", async () => {
    const travada = [pending(3), pending(4, undefined, "espera dev: falta em clientea/dev")];
    const calls = fakeApi([...base(BIA), ...target1({ pending: travada }), moved]);
    const { unmount } = renderAt("/databases/1");
    const c = await card();
    expect(within(c).getByLabelText("Fora da ordem")).toHaveTextContent("WL 4: espera dev: falta em clientea/dev");
    const go = within(c).getByRole("button", { name: "Segure para aplicar até 4.0" });
    expect(go).toBeDisabled();
    await userEvent.type(within(c).getByLabelText("Motivo para furar a ordem"), "hotfix do pagamento");
    await hold(go);
    expect(post(calls)).toEqual({ whitelabel: 4, client: 0, override_reason: "hotfix do pagamento" });
    unmount();
    fakeApi([...base({ ...ANA, can_deploy_dev: true }), ...target1({ pending: travada })]);
    renderAt("/databases/1");
    expect(await screen.findByText("Só um DBA pode furar a ordem.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /^WL 3/ }));   // sem a travada, o normal volta
    expect(screen.getByRole("button", { name: "Segure para aplicar até 3.0" })).toBeEnabled();
  });

  it("um 409 da API aparece como mensagem", async () => {
    fakeApi([...base(BIA), ...target1(), { ...moved, status: 409,
      body: { type: "about:blank", title: "Conflito", status: 409, detail: "Já existe um deploy na fila ou rodando neste banco." } }]);
    renderAt("/databases/1");
    await hold(await screen.findByRole("button", { name: "Segure para aplicar até 4.0" }));
    expect(await screen.findByText(/Já existe um deploy/)).toBeInTheDocument();
  });

  it("diz quando a versão foi revertida ou tem reversão em andamento", async () => {
    fakeApi([...base(BIA), ...target1({ applied: [applied(2, { reverted_by_release: "WL 5" }), applied(1, { release_revert_request_id: 40 })] })]);
    renderAt("/databases/1");
    expect(await screen.findByRole("button", { name: /^WL 2/ })).toHaveTextContent("revertida pela WL 5");
    expect(screen.getByRole("button", { name: /^WL 1/ })).toHaveTextContent("reversão #40 em andamento");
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

describe("andamento do deploy", () => {
  it("rodando: conta o lote inteiro, marca a versão da vez e trava o botão", async () => {
    // O histórico (50 mais novos) não traz a que está rodando: num deploy grande é o normal.
    fakeApi([...base(BIA), ...target1({ progress: progress(), history: [deployment({ id: 90, status: "queued", log: null })] })]);
    renderAt("/databases/1");
    expect(await screen.findByText("Aplicando a WL 4")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Andamento do deploy" });
    expect(bar).toHaveAttribute("aria-valuenow", "34");
    expect(bar).toHaveAttribute("aria-valuemax", "83");
    expect(within(bar).getByText("WL 3").parentElement).toHaveClass("done");
    expect(within(bar).getByText("WL 4").parentElement).toHaveClass("now");
    expect(screen.getByText("#446 Cria cupons")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Segure/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^WL 4/ })).not.toBeInTheDocument();   // as linhas só mostram, sem escolher
  });

  it("falhou: diz onde parou e abre o log da que falhou", async () => {
    fakeApi([...base(BIA), ...target1({ progress: progress({ status: "failed" }) }),
      { path: "/deployments/84", body: deployment({ id: 84, status: "failed", log: "ERROR: deu ruim" }) }]);
    renderAt("/databases/1");
    expect(await screen.findByText("Parou na WL 4")).toBeInTheDocument();
    expect(screen.getByText("A #446 falhou. As 48 seguintes não rodaram.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Ver o log" }));
    expect(await screen.findByText("ERROR: deu ruim")).toBeInTheDocument();
  });

  it("terminado antes de abrir a tela: não mostra a barra", async () => {
    fakeApi([...base(BIA), ...target1({ progress: progress({ status: "succeeded", done: 83, current: null }) })]);
    renderAt("/databases/1");
    await card();
    expect(screen.queryByRole("progressbar")).not.toBeInTheDocument();
  });
});
