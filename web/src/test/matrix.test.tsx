import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ANA, DEV_USERS, fakeApi, TARGETS } from "./fakeApi";
import { renderAt } from "./render";
import type { MatrixState, VersionMatrix } from "../types";

const base = [{ path: "/me", body: ANA }, { path: "/auth/dev-users", body: DEV_USERS }];
const v = (n: number, scope = "whitelabel") => ({ version_number: n, migration_id: 100 + n, request_id: 10 + n, title: `Versão ${n}`, scope });
const cells = (states: Record<number, MatrixState>) =>
  Object.entries(states).sort(([a], [b]) => Number(b) - Number(a)).map(([n, state]) => ({ version_number: Number(n), state }));

const MATRIX: VersionMatrix = {
  versions: [v(4), v(3, "client:outro"), v(2), v(1)],
  targets: [
    { ...TARGETS[0], current_version: 2, pending_count: 1, cells: cells({ 4: "failed", 3: "not_applicable", 2: "applied", 1: "applied" }) },
    { ...TARGETS[1], current_version: 1, pending_count: 2, cells: cells({ 4: "pending", 3: "not_applicable", 2: "running", 1: "applied" }) },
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
    expect(screen.getByRole("link", { name: "#14 Versão 4" })).toHaveAttribute("href", "/requests/14");
  });

  it("compara cada banco com o dev do mesmo cliente", async () => {
    fakeApi([...base, { path: "/version-matrix", body: MATRIX }]);
    renderAt("/matrix");
    const box = (await screen.findByText("Comparação com o dev")).closest("section")!;
    expect(within(box).getByText("clientea/prod está 1 versão atrás de clientea/dev")).toBeInTheDocument();
  });

  it("sem versões avisa", async () => {
    fakeApi([...base, { path: "/version-matrix", body: { versions: [], targets: [] } }]);
    renderAt("/matrix");
    expect(await screen.findByText("Nenhuma versão mergeada ainda.")).toBeInTheDocument();
  });
});
