import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, applied, BIA, deployment, detail, DEV_USERS, driftCheck, driftFix, fakeApi, pending, TARGETS } from "./fakeApi";
import { hold } from "./hold";
import { renderAt } from "./render";

const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/dev-users", body: DEV_USERS },
  { path: "/target-databases", body: { items: TARGETS } },
  { path: "/target-databases/1/applied-migrations", body: { items: [applied(2), applied(1)] } },
  { path: "/target-databases/1/pending", body: { items: [pending(3)] } },
  { path: "/target-databases/1/deploy-progress", body: { progress: null } },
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
    expect(within(dev).getByText("drift: desfazer testado")).toBeInTheDocument();
    expect(within(dev).getByRole("link", { name: "drift: desfazer testado" })).toHaveAttribute("href", "/databases/1#drift");
    const prod = screen.getByRole("link", { name: "clientea/prod" }).closest("tr")!;
    expect(within(prod).getByText("não comparado")).toBeInTheDocument();
  });

  it("amarelo: uma mudança por linha, a mais ou faltando no banco; sem correção, o SQL fica embaixo", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ items: [
      { object_key: "iam.member", object_type: "TABLE", kind: "changed",
        photo_ddl: "CREATE TABLE iam.member (\n    id bigint,\n    phone text\n);",
        expected_ddl: "CREATE TABLE iam.member (\n    id bigint,\n    email text\n);",
        revert_sql: "ALTER TABLE iam.member DROP COLUMN phone;", renamed: [], cascade: [] },
      { object_key: "iam.ix_member_phone", object_type: "INDEX", kind: "extra",
        photo_ddl: "CREATE INDEX ix_member_phone ON iam.member (phone);", expected_ddl: null,
        revert_sql: "DROP INDEX iam.ix_member_phone;", renamed: [], cascade: [] }] }), history: [] } }]);
    const panel = await openDrift();
    const list = await within(panel).findByRole("list", { name: "Diferenças" });
    const rows = within(list).getAllByRole("listitem").map((li) => li.textContent);
    expect(rows).toEqual([
      expect.stringMatching(/^a mais no banco\s*phone text/),
      expect.stringMatching(/^falta no banco\s*email text/),
      expect.stringMatching(/^a mais no banco\s*CREATE INDEX ix_member_phone/),
    ]);
    expect(within(panel).getByText(/esperado v0 \+ WL 1, WL 2/)).toBeInTheDocument();
    expect(within(panel).getByText("SQL que desfaz o drift")).toBeInTheDocument();
    expect(within(panel).queryByRole("complementary")).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Verificar agora" })).not.toBeInTheDocument();
  });

  it("vermelho: o painel ao lado diz por que o DBA precisa analisar", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: {
      latest: driftCheck({ color: "red", reasons: ["a volta apaga a coluna iam.member.phone, que tem dados no banco"] }),
      history: [] } }]);
    const panel = await openDrift();
    const why = await within(panel).findByRole("complementary", { name: "Motivos do vermelho" });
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

  it("correção aguardando DBA: o painel diz o que roda e o DBA desfaz segurando", async () => {
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } },
      { method: "POST", path: "/drift-fixes/4/decision", body: driftFix({ status: "approved" }) }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("complementary", { name: "Correção de drift" });
    expect(within(card).getByText("aguardando DBA")).toBeInTheDocument();
    expect(within(card).getByRole("heading", { name: "Desfazer no banco?" })).toBeInTheDocument();
    const runs = within(card).getByRole("list", { name: "O que roda no banco" });
    expect(within(runs).getByText("apagar a coluna iam.member.phone")).toHaveClass("tone-bad");
    expect(within(card).getByText("✓ lint sem avisos")).toBeInTheDocument();
    // com correção, o SQL fica só no painel
    expect(within(panel).queryByText("SQL que desfaz o drift")).not.toBeInTheDocument();
    await hold(within(card).getByRole("button", { name: "Segure para desfazer no banco" }));
    expect(calls.find((c) => c.method === "POST" && c.path === "/drift-fixes/4/decision")!.body)
      .toEqual({ decision: "approved", reason: null });
  });

  it("ignorar pede motivo", async () => {
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } },
      { method: "POST", path: "/drift-fixes/4/decision", body: driftFix({ status: "rejected", reason: "hotfix" }) }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("complementary", { name: "Correção de drift" });
    await userEvent.click(within(card).getByRole("button", { name: "Ignorar…" }));
    const send = within(card).getByRole("button", { name: "Confirmar" });
    expect(send).toBeDisabled();
    await userEvent.type(within(card).getByRole("textbox", { name: "Motivo da recusa" }), "hotfix");
    await userEvent.click(send);
    expect(calls.find((c) => c.method === "POST" && c.path === "/drift-fixes/4/decision")!.body)
      .toEqual({ decision: "rejected", reason: "hotfix" });
  });

  it("manter no banco cria a requisição, com a demanda opcional, e abre ela", async () => {
    const created = detail({ id: 40, title: "Mantém o drift de clientea/dev: iam.member" });
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix(), keep_request: null } },
      { method: "POST", path: "/target-databases/1/drift/keep", status: 201, body: created },
      { path: "/requests/40", body: created }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("complementary", { name: "Correção de drift" });
    await userEvent.click(within(card).getByRole("button", { name: "Manter no banco…" }));
    const form = within(card).getByLabelText("Manter no banco");
    expect(form).toHaveTextContent("neste banco, o deploy só registra");
    await userEvent.type(within(form).getByRole("textbox", { name: "Demanda do Jira" }), "DB-312");
    await userEvent.click(within(form).getByRole("button", { name: "Criar requisição" }));
    expect(await screen.findByRole("heading", { name: /#40 Mantém o drift/ })).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST" && c.path === "/target-databases/1/drift/keep")!.body).toEqual({ jira_issue: "DB-312" });
  });

  it("vermelho também oferece manter", async () => {
    fakeApi([...base(BIA), { path: "/target-databases/1/drift",
      body: { latest: driftCheck({ color: "red", reasons: ["apagaria dados"] }), history: [], fix: null, keep_request: null } }]);
    const panel = await openDrift();
    const red = await within(panel).findByRole("complementary", { name: "Motivos do vermelho" });
    expect(within(red).getByRole("button", { name: "Manter no banco…" })).toBeInTheDocument();
  });

  it("com a requisição de manter aberta, o painel mostra ela", async () => {
    fakeApi([...base(BIA), { path: "/target-databases/1/drift",
      body: { latest: driftCheck(), history: [], fix: driftFix({ status: "rejected" }),
        keep_request: { id: 40, title: "Mantém o drift de clientea/dev: iam.member", status: "awaiting_dba" } } }]);
    const panel = await openDrift();
    const kept = await within(panel).findByRole("complementary", { name: "Drift mantido" });
    expect(within(kept).getByRole("link", { name: /#40 Mantém o drift/ })).toHaveAttribute("href", "/requests/40");
  });

  it("dev não vê manter no banco", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ color: "red", reasons: ["x"] }), history: [], fix: null, keep_request: null } }]);
    const panel = await openDrift();
    await within(panel).findByRole("complementary", { name: "Motivos do vermelho" });
    expect(within(panel).queryByRole("button", { name: "Manter no banco…" })).not.toBeInTheDocument();
  });

  it("dev vê a correção sem os botões", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("complementary", { name: "Correção de drift" });
    expect(within(card).queryByRole("button", { name: /desfazer/i })).not.toBeInTheDocument();
    expect(within(card).getByText("Quem decide é um DBA.")).toBeInTheDocument();
  });

  it("correção aplicada: o painel diz que o banco voltou e não há escolha", async () => {
    fakeApi([...base(BIA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ color: "ok", items: [], script_sql: null }),
      history: [], fix: driftFix({ status: "applied", decided_by: { id: 2, github_login: "bia" } as never }) } }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("complementary", { name: "Correção de drift" });
    expect(within(card).getByText("desfeito")).toBeInTheDocument();
    expect(within(card).getByRole("heading", { name: "Banco de volta ao esperado" })).toBeInTheDocument();
    expect(within(card).getByText("SQL que rodou")).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /desfazer/i })).not.toBeInTheDocument();
  });

  it("o DDL completo marca as linhas que saem e entram", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ items: [
      { object_key: "iam.member", object_type: "TABLE", kind: "changed",
        photo_ddl: "CREATE TABLE iam.member (\n    id bigint,\n    phone text\n);",
        expected_ddl: "CREATE TABLE iam.member (\n    id bigint\n);",
        revert_sql: "ALTER TABLE iam.member DROP COLUMN phone;", renamed: [], cascade: [] }] }), history: [] } }]);
    const panel = await openDrift();
    await userEvent.click(await within(panel).findByText("DDL completo"));
    const marked = within(panel).getAllByText((_, el) => el?.textContent?.trim() === "phone text").find((el) => el.hasAttribute("data-diff"));
    expect(marked).toHaveAttribute("data-diff", "del");
  });

  it("o SQL vira frases do que roda", async () => {
    const { sqlActions } = await import("../components/DriftPanel");
    expect(sqlActions("-- changed: table cms.e\nDROP INDEX cms.ix_a;\n\nALTER TABLE cms.e DROP COLUMN a;\n"
      + "CREATE UNIQUE INDEX CONCURRENTLY ix_b ON cms.e (b);\nALTER TABLE ONLY cms.e ALTER COLUMN b SET NOT NULL;\n"
      + "ALTER TABLE cms.e RENAME COLUMN x TO y;\nDROP VIEW IF EXISTS cms.v;"))
      .toEqual(["apagar o índice cms.ix_a", "apagar a coluna cms.e.a", "criar o índice ix_b",
        "tornar obrigatória a coluna cms.e.b", "renomear a coluna cms.e.x para y", "apagar view cms.v"]);
  });

  it("a Fila do DBA lista as correções de drift com link para o banco", async () => {
    fakeApi([...base(BIA), { path: /^\/review-queue/, body: { items: [], next_cursor: null } },
      { path: "/drift-fixes", body: { items: [driftFix()] } }]);
    renderAt("/review");
    const sec = await screen.findByRole("region", { name: "Correções de drift" });
    expect(within(sec).getByRole("link", { name: /Correção #4 · clientea\/dev/ })).toHaveAttribute("href", "/databases/1#drift");
  });

  it("avisos do lint aparecem no painel da correção", async () => {
    fakeApi([...base(BIA), { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix({
      script_sql: "CREATE INDEX ix_member_name ON iam.member (name);",
      lint: [{ rule: "require-concurrent-index-creation", level: "warning", message: "Criar índice sem CONCURRENTLY trava as escritas.",
        statement: "CREATE INDEX ix_member_name ON iam.member (name);" }] }) } }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("complementary", { name: "Correção de drift" });
    expect(within(card).getByText("! 1 aviso(s) do lint")).toBeInTheDocument();
    expect(within(card).getByText("require-concurrent-index-creation")).toBeInTheDocument();
  });
});
