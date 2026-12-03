import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { ANA, DEV_USERS, fakeApi, request, VIEWER } from "./fakeApi";
import { renderAt } from "./render";

const base = (me: unknown) => [
  { path: "/me", body: me },
  { path: "/auth/config", body: { mode: "dev", org: null } },
  { path: "/auth/dev-users", body: DEV_USERS },
];
const TOKEN = { id: 4, name: "notebook", token_prefix: "hub_Ab12cD34", created_at: "2026-12-03T12:00:00Z",
  expires_at: "2027-03-03T12:00:00Z", last_used_at: null, revoked_at: null };

describe("Integrar ao Claude", () => {
  it("gera a chave, mostra os comandos já com ela e avisa quando a primeira chamada chega", async () => {
    const calls = fakeApi([...base(ANA),
      { path: "/me/tokens", body: { items: [{ ...TOKEN, last_used_at: "2026-12-03T12:01:00Z" }] } },
      { method: "POST", path: "/me/tokens", status: 201, body: { ...TOKEN, token: "hub_Ab12cD34segredo" } }]);
    renderAt("/integrar");
    expect(await screen.findByRole("heading", { name: "Integrar ao Claude" })).toBeInTheDocument();
    expect(screen.getAllByText(/<sua-chave>/).length).toBeGreaterThan(0);

    await userEvent.clear(screen.getByLabelText("Nome da chave"));
    await userEvent.type(screen.getByLabelText("Nome da chave"), "notebook");
    await userEvent.click(screen.getByRole("button", { name: "Gerar chave" }));

    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ name: "notebook", expires_in_days: 90 }));
    expect(await screen.findByLabelText("Chave gerada")).toHaveTextContent("hub_Ab12cD34segredo");
    const cmd = screen.getByLabelText(/Cole no terminal/);
    expect(cmd.textContent).toBe('claude mcp add --transport http --scope user hub-migrations http://localhost:3000/api/v1/mcp '
      + '--header "Authorization: Bearer hub_Ab12cD34segredo" && claude plugin marketplace add fiorellilucas1/migrations-hub '
      + "&& claude plugin install hub-migrations@migrations-hub");
    expect(screen.getByText("✓ Conectado como dev-ana")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: "Cursor" }));
    expect(screen.getByLabelText(/cursor\/mcp.json/).textContent).toContain('"Authorization": "Bearer hub_Ab12cD34segredo"');
  });

  it("lista as conexões e desconecta", async () => {
    const calls = fakeApi([...base(ANA), { path: "/me/tokens", body: { items: [TOKEN] } },
      { method: "DELETE", path: "/me/tokens/4", status: 204 }]);
    window.confirm = () => true;
    renderAt("/integrar");
    const list = await screen.findByRole("region", { name: "Conexões ativas" });
    expect(await within(list).findByText("notebook")).toBeInTheDocument();
    expect(within(list).getByText("nunca")).toBeInTheDocument();
    await userEvent.click(within(list).getByRole("button", { name: "Desconectar" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/me/tokens/4")).toBe(true));
  });

  it("leitor não vê o menu", async () => {
    fakeApi([...base(VIEWER), { path: /^\/requests/, body: { items: [], next_cursor: null } }]);
    renderAt("/");
    await screen.findByRole("link", { name: "Requisições" });
    expect(screen.queryByRole("link", { name: "Integrar ao Claude" })).not.toBeInTheDocument();
  });

  it("requisição criada pela IA tem o selo na lista", async () => {
    fakeApi([...base(ANA), { path: /^\/requests/, body: { items: [request({ created_via: "mcp" })], next_cursor: null } }]);
    renderAt("/");
    expect(await screen.findByText("via IA")).toBeInTheDocument();
  });
});
