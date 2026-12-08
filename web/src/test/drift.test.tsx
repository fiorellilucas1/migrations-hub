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
    expect(within(dev).getByText("drift: desfazer testado")).toBeInTheDocument();
    expect(within(dev).getByRole("link", { name: "drift: desfazer testado" })).toHaveAttribute("href", "/databases/1#drift");
    const prod = screen.getByRole("link", { name: "clientea/prod" }).closest("tr")!;
    expect(within(prod).getByText("não comparado")).toBeInTheDocument();
  });

  it("amarelo: cada diferença diz o que desfazer faz, com as linhas que mudam marcadas", async () => {
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ items: [
      { object_key: "iam.member", object_type: "TABLE", kind: "changed",
        photo_ddl: "CREATE TABLE iam.member (\n    id bigint,\n    phone text\n);",
        expected_ddl: "CREATE TABLE iam.member (\n    id bigint\n);",
        revert_sql: "ALTER TABLE iam.member DROP COLUMN phone;", renamed: [], cascade: [] },
      { object_key: "iam.ix_member_phone", object_type: "INDEX", kind: "extra",
        photo_ddl: "CREATE INDEX ix_member_phone ON iam.member (phone);", expected_ddl: null,
        revert_sql: "DROP INDEX iam.ix_member_phone;", renamed: [], cascade: [] }] }), history: [] } }]);
    const panel = await openDrift();
    const list = await within(panel).findByRole("generic", { name: "Diferenças" });
    expect(within(list).getByText("apagar a coluna iam.member.phone")).toBeInTheDocument();
    expect(within(list).getByText("apagar o índice iam.ix_member_phone")).toBeInTheDocument();
    expect(within(list).getByText("iam.ix_member_phone")).toBeInTheDocument();
    // só a linha que existe só no banco sai marcada
    expect(within(list).getByText("phone text")).toHaveAttribute("data-diff", "del");
    expect(within(list).getAllByText("id bigint,")[0]).not.toHaveAttribute("data-diff");
    expect(within(panel).getByText("SQL que desfaz o drift")).toBeInTheDocument();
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
    const steps = within(card).getByRole("list", { name: "Andamento" });
    expect(within(steps).getByText("Aguardando DBA").closest("li")).toHaveAttribute("aria-current", "step");
    const undo = within(card).getByRole("generic", { name: "Desfazer no banco" });
    expect(within(undo).getByText("apagar a coluna iam.member.phone")).toBeInTheDocument();
    await hold(within(undo).getByRole("button", { name: "Segure para desfazer no banco" }));
    expect(calls.find((c) => c.method === "POST" && c.path === "/drift-fixes/4/decision")!.body)
      .toEqual({ decision: "approved", reason: null });
  });

  it("recusar pede motivo", async () => {
    const calls = fakeApi([...base(BIA),
      { path: "/target-databases/1/drift", body: { latest: driftCheck(), history: [], fix: driftFix() } },
      { method: "POST", path: "/drift-fixes/4/decision", body: driftFix({ status: "rejected", reason: "hotfix" }) }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("generic", { name: "Correção de drift" });
    await userEvent.click(within(within(card).getByRole("generic", { name: "Não desfazer" })).getByRole("button", { name: "Recusar…" }));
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
    expect(within(card).queryByRole("button", { name: /desfazer/i })).not.toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Recusar…" })).not.toBeInTheDocument();
    expect(within(card).getByText(/Quem decide é um DBA/)).toBeInTheDocument();
  });

  it("correção aplicada: os passos chegam ao banco no esperado e não há escolha", async () => {
    fakeApi([...base(BIA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ color: "ok", items: [], script_sql: null }),
      history: [], fix: driftFix({ status: "applied", decided_by: { id: 2, github_login: "bia" } as never }) } }]);
    const panel = await openDrift();
    const card = await within(panel).findByRole("generic", { name: "Correção de drift" });
    expect(within(card).getByText("desfeita · banco no esperado")).toBeInTheDocument();
    expect(within(card).getByText("Banco no esperado")).toHaveClass("done");
    expect(within(card).queryByRole("generic", { name: "Desfazer no banco" })).not.toBeInTheDocument();
  });

  it("DDL longo: só as linhas que mudam, com contexto; dá para ver inteiro", async () => {
    const cols = Array.from({ length: 30 }, (_, i) => `    c${i} integer,`);
    const photo = ["CREATE TABLE iam.member (", ...cols, "    phone text", ");"].join("\n");
    const expected = ["CREATE TABLE iam.member (", ...cols.slice(0, -1), "    c29 integer", ");"].join("\n");
    fakeApi([...base(ANA), { path: "/target-databases/1/drift", body: { latest: driftCheck({ items: [
      { object_key: "iam.member", object_type: "TABLE", kind: "changed", photo_ddl: photo, expected_ddl: expected,
        revert_sql: "ALTER TABLE iam.member DROP COLUMN phone;", renamed: [], cascade: [] }] }), history: [] } }]);
    const panel = await openDrift();
    const list = await within(panel).findByRole("generic", { name: "Diferenças" });
    expect(within(list).getByText("phone text")).toHaveAttribute("data-diff", "del");
    expect(within(list).queryByText("c5 integer,")).not.toBeInTheDocument();
    expect(within(list).getAllByText(/linha\(s\) iguais/).length).toBeGreaterThan(0);
    await userEvent.click(within(list).getByRole("button", { name: "Ver o DDL inteiro" }));
    expect(within(list).getAllByText("c5 integer,").length).toBe(2);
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
