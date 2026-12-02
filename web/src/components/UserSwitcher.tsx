import { useEffect, useState } from "react";
import { api } from "../api";
import { useSession } from "../session";
import type { DevUser, User } from "../types";

const ROLE: Record<User["role"], string> = { viewer: "leitor", dev: "dev", dba: "dba" };

/**
 * Seletor de usuário.
 * - Modo dev (local e testes): troca pelo login com `github_id` na URL, para qualquer um.
 * - Modo github: "entrar como", só para quem tem `can_impersonate`; a pessoa simulada age com as permissões dela.
 */
export function UserSwitcher({ label = "Usuário" }: { label?: string }) {
  const { me, auth } = useSession();
  const [users, setUsers] = useState<DevUser[]>([]);
  const dev = auth.mode === "dev";
  const canImpersonate = !dev && !!me?.can_impersonate;
  useEffect(() => {
    if (dev) api.devUsers().then((r) => setUsers(r.items)).catch(() => setUsers([]));
    else if (canImpersonate) api.impersonateUsers().then((r) => setUsers(r.items)).catch(() => setUsers([]));
  }, [dev, canImpersonate]);
  if (!dev && !canImpersonate) return null;

  const choose = (githubId: number) => {
    if (dev) window.location.assign(api.loginUrl(githubId));
    else api.impersonate(githubId).then(() => window.location.assign("/"));   // recarrega tudo como a outra pessoa
  };
  const current = users.find((u) => u.github_login === me?.github_login);
  return (
    <label className="inline">
      <span className="muted">{dev ? label : "Entrar como"}</span>
      <select
        aria-label="Trocar de usuário"
        value={current?.github_id ?? ""}
        onChange={(e) => { if (e.target.value) choose(Number(e.target.value)); }}
      >
        {!current && <option value="">Entrar como…</option>}
        {users.map((u) => (
          <option key={u.github_id} value={u.github_id}>
            {u.github_login} ({ROLE[u.role]}{u.can_approve ? ", aprova" : ""})
          </option>
        ))}
      </select>
    </label>
  );
}

/** Faixa no topo enquanto alguém usa o hub como outra pessoa. */
export function ImpersonationBanner() {
  const { me } = useSession();
  if (!me?.impersonated_by) return null;
  return (
    <div className="impersonating" role="status">
      Você está como <strong>{me.github_login}</strong> ({ROLE[me.role]}{me.can_approve ? ", aprova" : ""}), com as permissões dessa pessoa.
      <button type="button" onClick={() => api.stopImpersonating().then(() => window.location.assign("/"))}>
        Voltar para {me.impersonated_by}
      </button>
    </div>
  );
}
