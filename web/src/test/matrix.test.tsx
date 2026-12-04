import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ANA, DEV_USERS, fakeApi, TARGETS } from "./fakeApi";
import { renderAt } from "./render";
import type { MatrixState, VersionMatrix } from "../types";

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }];
const v = (n: number, scope = "whitelabel:dev") => ({ version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope });
const cells = (states: Record<number, MatrixState>, reasons: Record<number, string> = {}) =>
  Object.entries(states).sort(([a], [b]) => Number(b) - Number(a))
    .map(([n, state]) => ({ version_number: Number(n), state, reason: reasons[Number(n)] ?? null }));

const MATRIX: VersionMatrix = {
  versions: [v(4), v(3, "outro:dev"), v(2), v(1)],
  targets: [
    { ...TARGETS[0], current_version: 2, pending_count: 1, cells: cells({ 4: "failed", 3: "not_applicable", 2: "applied", 1: "applied" }) },
    { ...TARGETS[1], current_version: 1, pending_count: 2,
      cells: cells({ 4: "blocked", 3: "not_applicable", 2: "running", 1: "applied" }, { 4: "espera dev: falta em clientea/dev" }) },
  ],
};

describe("matriz de versões", () => {
  it("mostra o estado de cada versão em cada banco e leva ao banco", async () => {
    fakeApi([...base, { path: "/version-matrix", body: MATRIX }]);
    renderAt("/matrix");
    expect(await screen.findByRole("heading", { name: "Matriz de versões" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "clientea/dev, versão 4: falhou" })).toHaveAttribute("href", "/databases/1");
    expect(screen.getByRole("link", { name: "clientea/prod, versão 2: rodando" })).toHaveAttribute("href", "/databases/2");
    expect(screen.getByLabelText("clientea/prod, versão 3: não se aplica").tagName).toBe("SPAN");
    expect(screen.getByRole("link", { name: "clientea/prod, versão 4: espera a ordem (espera dev: falta em clientea/dev)" }))
      .toHaveAttribute("title", "clientea/prod, versão 4: espera a ordem (espera dev: falta em clientea/dev)");
    expect(screen.getByRole("link", { name: "#14 Versão 4" })).toHaveAttribute("href", "/requests/14");
  });

  it("não compara ambientes: cada um tem as versões dele", async () => {
    fakeApi([...base, { path: "/version-matrix", body: MATRIX }]);
    renderAt("/matrix");
    await screen.findByRole("link", { name: "#14 Versão 4" });
    expect(screen.queryByText("Comparação com o dev")).not.toBeInTheDocument();
  });

  it("sem versões avisa", async () => {
    fakeApi([...base, { path: "/version-matrix", body: { versions: [], targets: [] } }]);
    renderAt("/matrix");
    expect(await screen.findByText("Nenhuma versão mergeada ainda.")).toBeInTheDocument();
  });
});
