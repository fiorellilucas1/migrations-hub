import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, applied, BIA, deployment, DEV_USERS, driftCheck, driftFix, fakeApi, pending, TARGETS } from "./fakeApi";
import { hold } from "./hold";
import { renderAt } from "./render";

const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/dev-users", body: DEV_USERS },
  { path: "/target-databases", body: { items: TARGETS } },
  { path: "/target-databases/1/applied-migrations", body: { items: [applied(2), applied(1)] } },
  { path: "/target-databases/1/pending", body: { items: [pending(3)] } },
  { path: /^\/deployments\?target_database_id=1/, body: { items: [deployment()], next_cursor: null } },
];

async function openDrift() {
  renderAt("/databases/1");
  await screen.findByRole("heading", { name: "clientea/dev" });
  await userEvent.click(screen.getByRole("tab", { name: /Drift/ }));
  return screen.findByRole("region", { name: "Drift" });
}

describe("drift do banco", () => {
  it("a lista de bancos mostra a cor do drift com link para a aba", async () => {
    fakeApi([...base(ANA)]);
    renderAt("/databases");
    const dev = (await screen.findByRole("link", { name: "clientea/dev" })).closest("tr")!;
    expect(within(dev).getByText("drift: volta testada")).toBeInTheDocument();
    expect(within(dev).getByRole("link", { name: "drift: volta testada" })).toHaveAttribute("href", "/databases/1#drift");
    const prod = screen.getByRole("link", { name: "clientea/prod" }).closest("tr")!;
    expect(within(prod).getByText("não comparado")).toBeInTheDocument();
  });

  it("amarelo: diferenças com banco × esperado e o SQL de volta; dev não pede comparação", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [] } }]);
    const panel = await openDrift();
    expect(await within(panel).findByText(/testado numa cópia do banco/)).toBeInTheDocument();
    expect(within(panel).getByText("iam.member")).toBeInTheDocument();
    expect(within(panel).getByText("diferente")).toBeInTheDocument();
    expect(within(panel).getByText("SQL de volta ao esperado")).toBeInTheDocument();
    expect(within(panel).getByText(/esperado: v0 \+ v1, v2/)).toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Verificar agora" })).not.toBeInTheDocument();
  });

  it("vermelho: mostra por que o DBA precisa analisar", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: {
      latest: driftCheck({ color: "red", reasons: ["a volta apaga a coluna iam.member.phone, que tem dados no banco"] }),
      history: [] } }]);
    const panel = await openDrift();
    const why = await within(panel).findByRole("generic", { name: "Motivos do vermelho" });
    expect(within(why).getByText(/tem dados no banco/)).toBeInTheDocument();
    // o selo da aba acompanha a última comparação (a lista dizia amarelo)
    expect(within(screen.getByRole("tab", { name: /Drift/ })).getByText("drift: DBA analisa")).toBeInTheDocument();
  });

  it("quem faz deploy pede a comparação e vê a fila", async () => {
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: null, history: [] } },
      { method: "POST", path: "/target-databases/1/drift", status: 202,
        body: driftCheck({ status: "queued", color: null, items: null, script_sql: null, reasons: null, finished_at: null }) }]);
    const panel = await openDrift();
    expect(await within(panel).findByText("Este banco ainda não foi comparado.")).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Verificar agora" }));
    expect(calls.some((c) => c.method === "POST" && c.path === "/target-databases/1/drift")).toBe(true);
  });

  it("escopo sem v0: não comparado, com o motivo", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: {
      latest: driftCheck({ status: "skipped", color: null, items: [], script_sql: null,
        reasons: ["o escopo clientea não tem v0 registrada: sem ela não há esperado para comparar."] }),
      history: [] } }]);
    const panel = await openDrift();
    expect(await within(panel).findByText(/Não comparado: o escopo clientea não tem v0/)).toBeInTheDocument();
    expect(within(screen.getByRole("tab", { name: /Drift/ })).getByText("sem v0")).toBeInTheDocument();
  });

  it("correção aguardando DBA: quem aprova aprova segurando; dev só vê", async () => {
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } },
      { method: "POST", path: "/drift-fixes/4/decision", body: driftFix({ status: "approved" }) }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("generic", { name: "Correção de drift" });
    expect(within(card).getByText("aguardando DBA")).toBeInTheDocument();
    await hold(within(card).getByRole("button", { name: "Segure para aprovar e rodar no banco" }));
    expect(calls.find((c) => c.method === "POST" && c.path === "/drift-fixes/4/decision")!.body)
      .toEqual({ decision: "approved", reason: null });
  });

  it("recusar pede motivo", async () => {
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } },
      { method: "POST", path: "/drift-fixes/4/decision", body: driftFix({ status: "rejected", reason: "hotfix" }) }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("generic", { name: "Correção de drift" });
    await userEvent.click(within(card).getByRole("button", { name: "Recusar…" }));
    const send = within(card).getByRole("button", { name: "Recusar" });
    expect(send).toBeDisabled();
    await userEvent.type(within(card).getByRole("textbox", { name: "Motivo da recusa" }), "hotfix");
    await userEvent.click(send);
    expect(calls.find((c) => c.method === "POST" && c.path === "/drift-fixes/4/decision")!.body)
      .toEqual({ decision: "rejected", reason: "hotfix" });
  });

  it("dev vê a correção sem os botões", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("generic", { name: "Correção de drift" });
    expect(within(card).queryByRole("button", { name: /aprovar/ })).not.toBeInTheDocument();
  });

  it("a Fila do DBA lista as correções de drift com link para o banco", async () => {
    fakeApi([...base(BIA), { path: /^\/review-queue/, body: { items: [], next_cursor: null } },
      { path: "/drift-fixes", body: { items: [driftFix()] } }]);
    renderAt("/review");
    const sec = await screen.findByRole("region", { name: "Correções de drift" });
    expect(within(sec).getByRole("link", { name: /Correção #4 · clientea\/dev/ })).toHaveAttribute("href", "/databases/1#drift");
  });

  it("avisos do lint aparecem no cartão da correção", async () => {
    fakeApi([...base(BIA), { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix({
      script_sql: "CREATE INDEX ix_member_name ON iam.member (name);",
      lint: [{ rule: "require-concurrent-index-creation", level: "warning", message: "Criar índice sem CONCURRENTLY trava as escritas.",
        statement: "CREATE INDEX ix_member_name ON iam.member (name);" }] }) } }]);
    const panel = await openDrift();
    const warn = await within(panel).findByRole("generic", { name: "Avisos do lint" });
    expect(within(warn).getByText("require-concurrent-index-creation")).toBeInTheDocument();
  });
});
