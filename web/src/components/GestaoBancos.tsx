import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import type { Baseline, ScopeItem, TargetAdmin, TargetCreate } from "../types";
import { fmtTime } from "./CheckRunView";

const ENVS = ["dev", "stg", "prod"] as const;
const EMPTY: TargetCreate = { client: "", environment: "dev", host: "", port: 5432, database: "", username: "", password: "" };
const ORDER = ["prod", "stg", "dev"];
const busy = (t: TargetAdmin) => t.baseline_status === "pending" || t.baseline_status === "running" || t.baseline_status === "captured";

/** A v0 de um escopo: fixa (de onde veio, quando, quem) ou, sem v0, de qual banco do cliente tirar. */
function V0Row({ scope, v0, dbs, saving, onTake }: {
  scope: ScopeItem; v0: Baseline | undefined; dbs: TargetAdmin[]; saving: boolean; onTake: (t: TargetAdmin) => void;
}) {
  const sorted = [...dbs].sort((a, b) => ORDER.indexOf(a.environment) - ORDER.indexOf(b.environment));
  const [pick, setPick] = useState<number | null>(null);
  const chosen = sorted.find((t) => t.id === pick) ?? sorted[0];
  const taking = dbs.find(busy);
  const failed = dbs.find((t) => t.baseline_status === "error");
  return (
    <tr>
      <td><code>{scope.scope}</code>{scope.scope === "whitelabel" && <span className="muted small"> · todos os clientes</span>}</td>
      <td>
        {v0 ? (
          <span title={v0.commit_sha}><span className="badge ok">v0 fixa</span>{" "}
            <span className="small">{v0.source ? `de ${v0.source} · ` : ""}{fmtTime(v0.created_at)}{v0.created_by && ` · ${v0.created_by}`}</span></span>
        ) : taking ? <span className="badge run">tirando a v0 de {taking.client}/{taking.environment}…</span>
          : !dbs.length ? <span className="muted small">sem banco cadastrado: cadastre um abaixo</span>
          : <span className="muted small">sem v0{failed && <span className="bancos-erro"> · erro em {failed.environment}: {failed.baseline_error}</span>}</span>}
      </td>
      <td className="muted small">{scope.schema_ready ? "schema lido" : "lendo o schema…"}</td>
      <td style={{ textAlign: "right" }}>
        {!v0 && !taking && sorted.length > 0 && (
          <span className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
            <select aria-label={`Banco da v0 de ${scope.scope}`} value={chosen.id} onChange={(e) => setPick(Number(e.target.value))}>
              {sorted.map((t) => <option key={t.id} value={t.id}>{t.client}/{t.environment}</option>)}
            </select>
            <button type="button" className="primary" disabled={saving} onClick={() => onTake(chosen)}>Tirar a v0</button>
          </span>
        )}
      </td>
    </tr>
  );
}

/**
 * Gestão > Bancos. Em cima, a v0 de cada escopo (`whitelabel` e cada cliente): tirada uma vez de um banco cadastrado
 * do cliente (o padrão é o de prod) e fixa depois disso. Ela vale para os três ambientes do cliente. Embaixo, os
 * bancos: recebem os deploys do cliente e são a fonte da v0. A senha é cifrada no servidor e nunca volta para a tela.
 */
export function GestaoBancos() {
  const [items, setItems] = useState<TargetAdmin[] | null>(null);
  const [scopes, setScopes] = useState<ScopeItem[] | null>(null);
  const [v0s, setV0s] = useState<Baseline[]>([]);
  const [form, setForm] = useState<TargetCreate>(EMPTY);
  const [editing, setEditing] = useState<TargetAdmin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => Promise.all([api.listTargetAdmin(), api.listScopes(), api.listBaselines()])
    .then(([t, s, b]) => { setItems(t.items); setScopes(s.items); setV0s(b.items); })
    .catch((e) => setError((e as Error).message)), []);
  useEffect(() => { void load(); }, [load]);
  // Enquanto a v0 é tirada e o runner relê o schema do escopo, atualiza sozinho.
  useEffect(() => {
    if (!scopes?.some((s) => !s.schema_ready) && !items?.some(busy)) return;
    const t = setTimeout(() => void load(), 3000);
    return () => clearTimeout(t);
  }, [scopes, items, load]);

  async function run(fn: () => Promise<unknown>, ok: string) {
    setError(null); setNotice(null); setSaving(true);
    try { await fn(); setNotice(ok); await load(); return true; }
    catch (e) { setError((e as Error).message); return false; }
    finally { setSaving(false); }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (editing) {
      const body = { host: form.host, port: form.port, database: form.database, username: form.username,
        ...(form.password ? { password: form.password } : {}) };
      if (await run(() => api.updateTarget(editing.id, body), `Banco ${editing.client}/${editing.environment} atualizado.`)) {
        setEditing(null); setForm(EMPTY);
      }
    } else if (await run(() => api.createTarget(form), `Banco ${form.client}/${form.environment} cadastrado.`)) {
      setForm(EMPTY);
    }
  }

  function edit(t: TargetAdmin) {
    setEditing(t);
    setForm({ client: t.client, environment: t.environment, host: t.host ?? "", port: t.port ?? 5432,
      database: t.database ?? "", username: t.username ?? "", password: "" });
  }

  const take = (t: TargetAdmin) =>
    void run(() => api.requestTargetBaseline(t.id), `Tirando a v0 de ${t.client} a partir de ${t.client}/${t.environment}.`);

  const set = (k: keyof TargetCreate) => (e: { target: { value: string } }) =>
    setForm({ ...form, [k]: k === "port" ? Number(e.target.value) : e.target.value });
  const current = (scope: string) => v0s.find((b) => b.scope === scope);   // a lista vem da mais nova para a mais antiga

  return (
    <section className="stack" style={{ gap: 16 }} aria-label="Bancos de destino">
      <div className="stack" style={{ gap: 4 }}>
        <h1>Bancos</h1>
        <span className="muted small">
          O escopo de uma requisição é <code>whitelabel</code> (vale para todos os clientes) ou um cliente. O schema do
          editor e os checks partem da v0 do escopo mais as versões que valem para ele. Cada banco cadastrado recebe os
          deploys do cliente (de dev para stg e prod, nessa ordem) e pode ser a fonte da v0.
        </span>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

      <section className="panel" aria-label="v0 dos escopos">
        <h2 style={{ margin: 0 }}>v0 dos escopos</h2>
        <span className="muted small">
          O schema de um banco do cliente (<code>pg_dump --schema-only</code>), tirado uma vez. Use o de prod: ele vale
          para os três ambientes. Depois de tirada, a v0 é fixa. Um cliente aparece aqui quando tem um banco cadastrado;
          o whitelabel, com um banco do cliente <code>whitelabel</code>.
        </span>
        {!scopes ? <p className="muted">Carregando…</p> : (
          <div style={{ overflowX: "auto" }}>
            <table className="bancos-table">
              <thead><tr><th>Escopo</th><th>v0</th><th>Schema</th><th /></tr></thead>
              <tbody>{scopes.map((s) => <V0Row key={s.scope} scope={s} v0={current(s.scope)} saving={saving} onTake={take}
                dbs={(items ?? []).filter((t) => t.client === s.scope && t.is_active && !t.from_env)} />)}</tbody>
            </table>
          </div>
        )}
      </section>

      <form className="panel stack" onSubmit={submit} aria-label={editing ? "Editar banco" : "Cadastrar banco"}>
        <h2 style={{ margin: 0 }}>{editing ? `Editar ${editing.client}/${editing.environment}` : "Cadastrar banco"}</h2>
        <div className="bancos-form">
          <label>Cliente<input aria-label="Cliente" className="mono" value={form.client} onChange={set("client")}
            pattern="[a-z0-9_-]+" title="minúsculas, números, _ e -" required disabled={!!editing} placeholder="flamengo" /></label>
          <label>Ambiente<select aria-label="Ambiente" value={form.environment} onChange={set("environment")} disabled={!!editing}>
            {ENVS.map((e) => <option key={e} value={e}>{e}</option>)}</select></label>
          <label className="wide">Host<input aria-label="Host" className="mono" value={form.host} onChange={set("host")} required
            placeholder="host.docker.internal" /></label>
          <label>Porta<input aria-label="Porta" type="number" min={1} max={65535} value={form.port} onChange={set("port")} required /></label>
          <label>Banco<input aria-label="Banco" className="mono" value={form.database} onChange={set("database")} required /></label>
          <label>Usuário<input aria-label="Usuário" className="mono" value={form.username} onChange={set("username")} required
            autoComplete="off" /></label>
          <label>Senha<input aria-label="Senha" type="password" value={form.password} onChange={set("password")}
            required={!editing} autoComplete="new-password" placeholder={editing ? "(mantém a atual)" : ""} /></label>
        </div>
        <span className="muted small">
          O deploy precisa de um usuário que altere o schema. O servidor só conecta nos host:porta liberados em
          <code> HUB_TARGET_ALLOWED</code>.
        </span>
        <div className="row">
          <button type="submit" className="primary" disabled={saving}>{editing ? "Salvar" : "Cadastrar"}</button>
          {editing && <button type="button" onClick={() => { setEditing(null); setForm(EMPTY); }}>Cancelar</button>}
        </div>
      </form>

      <section className="panel" aria-label="Bancos cadastrados">
        {!items ? <p className="muted">Carregando…</p> : !items.length ? <p className="muted">Nenhum banco cadastrado.</p> : (
          <div style={{ overflowX: "auto" }}>
            <table className="bancos-table">
              <thead><tr><th>Banco</th><th>Conexão</th><th /></tr></thead>
              <tbody>
                {items.map((t) => (
                  <tr key={t.id} className={t.is_active ? undefined : "inactive"}>
                    <td><code>{t.client}/{t.environment}</code>{!t.is_active && <span className="badge"> desativado</span>}</td>
                    <td className="mono small">{t.host ? `${t.username}@${t.host}:${t.port}/${t.database}`
                      : <span className="muted">variáveis de ambiente (testes)</span>}</td>
                    <td className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      {!t.from_env && t.is_active && <button type="button" onClick={() => edit(t)}>Editar</button>}
                      {!t.from_env && (
                        <button type="button" onClick={() => void run(() => api.updateTarget(t.id, { is_active: !t.is_active }),
                          `${t.client}/${t.environment} ${t.is_active ? "desativado" : "reativado"}.`)}>{t.is_active ? "Desativar" : "Reativar"}</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </section>
  );
}
