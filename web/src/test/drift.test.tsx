import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, applied, BIA, deployment, DEV_USERS, driftCheck, fakeApi, pending, TARGETS } from "./fakeApi";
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
});
