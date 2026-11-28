import { useEffect, useState } from "react";
import { api } from "../api";
import { useSession } from "../session";
import type { DevUser } from "../types";

/** Modo dev: troca de usuário pelo login com `github_id` na URL. A API redireciona de volta para o front. */
export function UserSwitcher() {
  const { me } = useSession();
  const [users, setUsers] = useState<DevUser[]>([]);
  useEffect(() => { api.devUsers().then((r) => setUsers(r.items)).catch(() => setUsers([])); }, []);

  const current = users.find((u) => u.github_login === me?.github_login);
  return (
    <label className="inline">
      <span className="muted">Usuário</span>
      <select
        aria-label="Trocar de usuário"
        value={current?.github_id ?? ""}
        onChange={(e) => { if (e.target.value) window.location.assign(api.loginUrl(Number(e.target.value))); }}
      >
        {!current && <option value="">Entrar como…</option>}
        {users.map((u) => (
          <option key={u.github_id} value={u.github_id}>
            {u.github_login} ({u.role}{u.can_approve ? ", aprova" : ""})
          </option>
        ))}
      </select>
    </label>
  );
}
