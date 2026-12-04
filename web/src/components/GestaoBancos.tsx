import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import type { TargetAdmin, TargetCreate } from "../types";
import { fmtTime } from "./CheckRunView";

const POLL_MS = 3000;
const ENVS = ["dev", "stg", "prod"] as const;
type Form = TargetCreate & { wave: number };
const EMPTY: Form = { client: "", environment: "dev", host: "", port: 5432, database: "", username: "", password: "", wave: 1 };
const busy = (items: TargetAdmin[] | null) =>
  !!items?.some((t) => t.baseline_status === "pending" || t.baseline_status === "running" || t.baseline_status === "captured");

/** O estado da v0 do banco, numa linha. */
function V0({ t }: { t: TargetAdmin }) {
  if (t.from_env) return <span className="muted small">conexão das variáveis de ambiente (testes)</span>;
  switch (t.baseline_status) {
    case "pending": return <span className="badge run">na fila</span>;
    case "running": return <span className="badge run">tirando a v0…</span>;
    case "captured": return <span className="badge run">registrando a v0…</span>;
    case "ok": return <span className="badge ok" title={t.baseline_commit ?? undefined}>v0 de {fmtTime(t.baseline_at)}</span>;
    case "error": return <span className="badge bad">erro</span>;
    default: return <span className="muted small">sem v0</span>;
  }
}

/**
 * Gestão > Bancos: cadastrar os bancos de destino. Cada banco é um escopo (`cliente:ambiente`). A senha é cifrada no
 * servidor e nunca volta para a tela. No cadastro, o deployer testa a conexão e tira a v0 (o schema do banco), que
 * vira a baseline dos checks desse escopo.
 */
export function GestaoBancos() {
  const [items, setItems] = useState<TargetAdmin[] | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [editing, setEditing] = useState<TargetAdmin | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => api.listTargetAdmin().then((r) => { setItems(r.items); }).catch((e) => setError((e as Error).message)), []);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (!busy(items)) return;
    const t = setTimeout(() => void load(), POLL_MS);
    return () => clearTimeout(t);
  }, [items, load]);

  async function run(fn: () => Promise<unknown>, ok: string) {
    setError(null); setNotice(null); setSaving(true);
    try { await fn(); setNotice(ok); await load(); return true; }
    catch (e) { setError((e as Error).message); return false; }
    finally { setSaving(false); }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (editing) {
      const body = { host: form.host, port: form.port, database: form.database, username: form.username, wave: form.wave,
        ...(form.password ? { password: form.password } : {}) };
      if (await run(() => api.updateTarget(editing.id, body), `Banco ${editing.client}/${editing.environment} atualizado.`)) {
        setEditing(null); setForm(EMPTY);
      }
    } else if (await run(() => api.createTarget(form), `Banco ${form.client}/${form.environment} cadastrado: tirando a v0.`)) {
      setForm(EMPTY);
    }
  }

  function edit(t: TargetAdmin) {
    setEditing(t);
    setForm({ client: t.client, environment: t.environment, host: t.host ?? "", port: t.port ?? 5432,
      database: t.database ?? "", username: t.username ?? "", password: "", wave: t.wave });
  }

  const set = (k: keyof Form) => (e: { target: { value: string } }) =>
    setForm({ ...form, [k]: k === "port" || k === "wave" ? Number(e.target.value) : e.target.value });

  return (
    <section className="stack" style={{ gap: 16 }} aria-label="Bancos de destino">
      <div className="stack" style={{ gap: 4 }}>
        <h1>Bancos</h1>
        <span className="muted small">
          Cada banco é um escopo (<code>cliente:ambiente</code>). <code>cliente</code> vale para os bancos do cliente em
          todos os ambientes; <code>whitelabel:ambiente</code>, para todos os bancos do ambiente; <code>whitelabel</code>,
          para todos. O whitelabel também é um cliente: cadastre os bancos dele aqui. No cadastro, o hub testa a conexão
          e tira a v0: o schema do banco, que é a baseline dos checks. Nada é gravado no banco.
        </span>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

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
          <label>Onda<input aria-label="Onda" type="number" min={1} value={form.wave} onChange={set("wave")} required
            title="No deploy de uma versão do whitelabel, a onda 2 espera todos os bancos da onda 1 do mesmo ambiente" /></label>
        </div>
        <span className="muted small">
          Use um usuário só de leitura quando der: a v0 só lê o schema. O deploy precisa de um usuário que altere o schema.
          O servidor só conecta nos host:porta liberados em <code>HUB_TARGET_ALLOWED</code>. Onda: no deploy de uma versão
          do whitelabel, o banco da onda 2 espera todos os da onda 1 do mesmo ambiente (use 1 para os pilotos).
        </span>
        <div className="row">
          <button type="submit" className="primary" disabled={saving}>{editing ? "Salvar" : "Cadastrar e tirar a v0"}</button>
          {editing && <button type="button" onClick={() => { setEditing(null); setForm(EMPTY); }}>Cancelar</button>}
        </div>
      </form>

      <section className="panel" aria-label="Bancos cadastrados">
        {!items ? <p className="muted">Carregando…</p> : !items.length ? <p className="muted">Nenhum banco cadastrado.</p> : (
          <div style={{ overflowX: "auto" }}>
            <table className="bancos-table">
              <thead><tr><th>Escopo</th><th>Onda</th><th>Conexão</th><th>v0</th><th /></tr></thead>
              <tbody>
                {items.map((t) => (
                  <tr key={t.id} className={t.is_active ? undefined : "inactive"}>
                    <td><code>{t.scope}</code>{!t.is_active && <span className="badge"> desativado</span>}</td>
                    <td className="num">{t.wave}</td>
                    <td className="mono small">{t.host ? `${t.username}@${t.host}:${t.port}/${t.database}` : "—"}</td>
                    <td>
                      <V0 t={t} />
                      {t.baseline_status === "error" && <div className="muted small bancos-erro">{t.baseline_error}</div>}
                    </td>
                    <td className="row" style={{ gap: 6, justifyContent: "flex-end" }}>
                      {!t.from_env && t.is_active && (
                        <>
                          <button type="button" onClick={() => edit(t)}>Editar</button>
                          <button type="button" disabled={t.baseline_status === "pending" || t.baseline_status === "running" || t.baseline_status === "captured"}
                            onClick={() => void run(() => api.requestTargetBaseline(t.id), `Tirando a v0 de ${t.scope} de novo.`)}>
                            Tirar a v0 de novo</button>
                        </>
                      )}
                      {!t.from_env && (
                        <button type="button" onClick={() => void run(() => api.updateTarget(t.id, { is_active: !t.is_active }),
                          `${t.scope} ${t.is_active ? "desativado" : "reativado"}.`)}>{t.is_active ? "Desativar" : "Reativar"}</button>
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
