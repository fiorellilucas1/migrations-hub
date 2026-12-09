import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { GestaoEscopos } from "../components/GestaoEscopos";
import { GestaoAlertas } from "./GestaoAlertas";
import { Switch } from "../components/Switch";
import { useSession } from "../session";
import type { UserAdmin, UserChange } from "../types";

const PER_PAGE = 8;
type Role = UserAdmin["role"];
type RoleFlag = "can_create" | "can_approve" | "can_merge" | "can_deploy_dev" | "can_deploy_stg" | "can_deploy_prod";
type Flag = RoleFlag | "can_manage_users" | "is_active";
type Field = Flag | "role";
const FIELDS: Field[] = ["role", "can_create", "can_approve", "can_merge", "can_deploy_dev", "can_deploy_stg",
  "can_deploy_prod", "can_manage_users", "is_active"];
const ROLE_FLAGS: RoleFlag[] = ["can_create", "can_approve", "can_merge", "can_deploy_dev", "can_deploy_stg", "can_deploy_prod"];

/** Permissões padrão de cada papel: as mesmas de ROLE_DEFAULTS em backend/app/routes/users.py. */
const ROLE_DEFAULTS: Record<Role, Record<RoleFlag, boolean>> = {
  viewer: { can_create: false, can_approve: false, can_merge: false, can_deploy_dev: false, can_deploy_stg: false, can_deploy_prod: false },
  dev: { can_create: true, can_approve: false, can_merge: false, can_deploy_dev: false, can_deploy_stg: false, can_deploy_prod: false },
  dba: { can_create: true, can_approve: true, can_merge: true, can_deploy_dev: true, can_deploy_stg: true, can_deploy_prod: true },
};
const ROLE_LABEL: Record<Role, string> = { viewer: "leitor", dev: "dev", dba: "dba" };

const COLUMNS: { flag: Flag; label: string; group?: boolean; tone?: "bad" }[] = [
  { flag: "can_create", label: "Criar" },
  { flag: "can_approve", label: "Aprovar" },
  { flag: "can_merge", label: "Mergear" },
  { flag: "can_deploy_dev", label: "dev", group: true },
  { flag: "can_deploy_stg", label: "stg" },
  { flag: "can_deploy_prod", label: "prod", tone: "bad" },
  { flag: "can_manage_users", label: "Gestor", group: true },
  { flag: "is_active", label: "Ativo" },
];
const LONG: Record<Flag, string> = {
  can_create: "Criar", can_approve: "Aprovar", can_merge: "Mergear", can_deploy_dev: "Deploy em dev",
  can_deploy_stg: "Deploy em stg", can_deploy_prod: "Deploy em prod", can_manage_users: "Gestor", is_active: "Ativo",
};

type Draft = Partial<Pick<UserAdmin, Field>>;

/** Por que a chave está travada, ou null se dá para mudar. Espelha as regras do PATCH /users. */
function lockReason(u: UserAdmin, flag: Flag, isSelf: boolean): string | null {
  if (u.role === "viewer" && (ROLE_FLAGS as Flag[]).includes(flag)) return "Leitor só vê. Troque o perfil para dar permissões.";
  if (flag === "can_approve" && u.role !== "dba") return "Só DBA aprova.";
  if (isSelf && flag === "can_manage_users") return "Você não pode tirar o seu próprio acesso de gestor.";
  if (isSelf && flag === "is_active") return "Você não pode desativar a si mesmo.";
  return null;
}

const initials = (u: UserAdmin) =>
  (u.name || u.github_login).split(/[\s-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase();

/** Gestão: três abas, Usuários (permissões), Escopos (cada escopo com a v0 e os bancos dele) e Alertas (regras do Discord). Só gestor. */
type Tab = "users" | "targets" | "alerts";
const TAB_HASH: Record<Tab, string | null> = { users: null, targets: "#escopos", alerts: "#alertas" };
const tabFromHash = (): Tab => (window.location.hash === "#escopos" ? "targets" : window.location.hash === "#alertas" ? "alerts" : "users");

export function Gestao() {
  const [tab, setTab] = useState<Tab>(tabFromHash);
  function pick(t: Tab) {
    setTab(t);
    window.history.replaceState(null, "", TAB_HASH[t] ?? window.location.pathname);
  }
  return (
    <>
      <div className="page-tabs" role="tablist" aria-label="Gestão">
        <button type="button" role="tab" aria-selected={tab === "users"} onClick={() => pick("users")}>Usuários</button>
        <button type="button" role="tab" aria-selected={tab === "targets"} onClick={() => pick("targets")}>Escopos</button>
        <button type="button" role="tab" aria-selected={tab === "alerts"} onClick={() => pick("alerts")}>Alertas</button>
      </div>
      {tab === "users" ? <GestaoUsuarios /> : tab === "targets" ? <GestaoEscopos /> : <GestaoAlertas />}
    </>
  );
}

/** Usuários: o gestor vê todos e muda o que cada um pode fazer. As mudanças se acumulam e vão juntas no Salvar. */
function GestaoUsuarios() {
  const { me, reload } = useSession();
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<UserAdmin[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [base, setBase] = useState<Record<number, UserAdmin>>({});
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // A busca espera a pessoa parar de digitar e volta para a página 1. Só quando o texto muda: sem isso, o timer
  // da montagem voltava para a página 1 quem trocava de página nos primeiros 250 ms.
  useEffect(() => {
    const v = query.trim();
    if (v === search) return;
    const t = setTimeout(() => { setSearch(v); setPage(1); }, 250);
    return () => clearTimeout(t);
  }, [query, search]);

  const load = useCallback(() => {
    setLoading(true);
    api.listUsers({ q: search, page, perPage: PER_PAGE })
      .then((r) => {
        setItems(r.items);
        setTotal(r.total);
        setBase((cur) => ({ ...cur, ...Object.fromEntries(r.items.map((u) => [u.id, u])) }));
        setError(null);
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }, [search, page]);
  useEffect(load, [load]);

  const pages = Math.max(1, Math.ceil(total / PER_PAGE));
  const effective = (u: UserAdmin): UserAdmin => ({ ...u, ...drafts[u.id] });

  const changes: UserChange[] = useMemo(() => Object.entries(drafts).flatMap(([id, d]) => {
    const orig = base[Number(id)];
    if (!orig) return [];
    const diff = Object.fromEntries(FIELDS.filter((f) => f in d && d[f] !== orig[f]).map((f) => [f, d[f]]));
    return Object.keys(diff).length ? [{ id: Number(id), ...diff } as UserChange] : [];
  }), [drafts, base]);
  const pending = changes.reduce((n, c) => n + Object.keys(c).length - 1, 0);

  const edit = (u: UserAdmin, next: Draft) => {
    setNotice(null);
    setDrafts((cur) => ({ ...cur, [u.id]: { ...cur[u.id], ...next } }));
  };
  const setRole = (u: UserAdmin, role: Role) => edit(u, { role, ...ROLE_DEFAULTS[role] });

  const save = () => {
    if (!changes.length) return;
    setSaving(true);
    api.patchUsers(changes)
      .then((r) => {
        setBase((cur) => ({ ...cur, ...Object.fromEntries(r.items.map((u) => [u.id, u])) }));
        setDrafts({});
        setError(null);
        setNotice(`${pending} ${pending === 1 ? "alteração salva" : "alterações salvas"}.`);
        load();
        if (me && changes.some((c) => c.id === me.id)) reload();
      })
      .catch((e) => setError(e.message))
      .finally(() => setSaving(false));
  };

  const first = total ? (page - 1) * PER_PAGE + 1 : 0;
  const last = Math.min(total, page * PER_PAGE);

  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <div className="stack" style={{ gap: 4 }}>
          <h1>Gestão</h1>
          <span className="muted small">{total} {total === 1 ? "usuário" : "usuários"}{search && ` com “${search}”`}</span>
        </div>
        <label className="gestao-search">
          Buscar usuário
          <input type="search" placeholder="login ou nome" value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
      </div>

      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

      <div className="panel gestao-table">
        <div className="table-scroll">
          <table>
            <thead>
              <tr className="groups">
                <th colSpan={2} />
                <th colSpan={4} className="group">Requisições</th>
                <th colSpan={3} className="group">Deploy</th>
                <th colSpan={2} className="group">Conta</th>
              </tr>
              <tr>
                <th scope="col">Usuário</th>
                <th scope="col">Perfil</th>
                <th scope="col" className="group c">Ler</th>
                {COLUMNS.map((c) => (
                  <th key={c.flag} scope="col" className={`c${c.group ? " group" : ""}${c.tone ? " prod" : ""}`}>{c.label}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {items.map((raw) => {
                const u = effective(raw);
                const orig = base[raw.id] ?? raw;
                const isSelf = me?.id === u.id;
                return (
                  <tr key={u.id} className={u.is_active ? undefined : "inactive"}>
                    <td>
                      <div className="who-cell">
                        <span className="avatar" aria-hidden="true">{initials(u)}</span>
                        <span className="stack" style={{ gap: 0 }}>
                          <span>{u.name || u.github_login}{isSelf && <span className="badge you">você</span>}</span>
                          <span className="mono small muted">{u.github_login}</span>
                        </span>
                      </div>
                    </td>
                    <td>
                      <select aria-label={`Perfil de ${u.github_login}`} value={u.role}
                        className={`role ${u.role}${u.role !== orig.role ? " changed" : ""}`}
                        onChange={(e) => setRole(raw, e.target.value as Role)}>
                        {(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
                      </select>
                    </td>
                    <td className="group c">
                      <Switch checked disabled label={`Ler — ${u.github_login}`} title="Todo usuário ativo vê o hub." onChange={() => {}} />
                    </td>
                    {COLUMNS.map((c) => {
                      const lock = lockReason(u, c.flag, isSelf);
                      return (
                        <td key={c.flag} className={`c${c.group ? " group" : ""}`}>
                          <Switch checked={u[c.flag]} label={`${LONG[c.flag]} — ${u.github_login}`} tone={c.tone}
                            disabled={!!lock} title={lock ?? undefined} changed={u[c.flag] !== orig[c.flag]}
                            onChange={(v) => edit(raw, { [c.flag]: v } as Draft)} />
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
          {!loading && !items.length && (
            <p className="muted empty">{search ? `Nenhum usuário com “${search}”. Tente pelo login do GitHub.` : "Nenhum usuário."}</p>
          )}
        </div>
        {total > 0 && (
          <div className="pager">
            <span className="muted small">{first}–{last} de {total}</span>
            <nav aria-label="Paginação" className="row" style={{ gap: 6 }}>
              <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)}>Anterior</button>
              {Array.from({ length: pages }, (_, i) => i + 1).map((n) => (
                <button key={n} type="button" className={n === page ? "current" : undefined}
                  aria-current={n === page ? "page" : undefined} onClick={() => setPage(n)}>{n}</button>
              ))}
              <button type="button" disabled={page >= pages} onClick={() => setPage(page + 1)}>Próxima</button>
            </nav>
          </div>
        )}
      </div>

      <div className={`savebar${pending ? " dirty" : ""}`}>
        <span role="status">{pending ? `${pending} ${pending === 1 ? "alteração não salva" : "alterações não salvas"}` : "Tudo salvo"}</span>
        <div className="row" style={{ gap: 8 }}>
          <button type="button" disabled={!pending || saving} onClick={() => { setDrafts({}); setNotice(null); }}>Descartar</button>
          <button type="button" className="primary" disabled={!pending || saving} onClick={save}>
            {saving ? "Salvando…" : "Salvar alterações"}
          </button>
        </div>
      </div>
      <span className="muted small">Toda alteração fica registrada com quem mudou e quando.</span>
    </section>
  );
}
