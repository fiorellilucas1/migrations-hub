import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api } from "../api";
import type { Baseline, ScopeItem, TargetAdmin, TargetCreate } from "../types";
import { fmtTime } from "./CheckRunView";

const ENVS = ["dev", "stg", "prod"] as const;
/** O conteúdo do arquivo como texto (FileReader: funciona em todo navegador). */
const readText = (file: File) => new Promise<string>((resolve, reject) => {
  const r = new FileReader();
  r.onload = () => resolve(String(r.result));
  r.onerror = () => reject(new Error(`Não deu para ler o arquivo ${file.name}.`));
  r.readAsText(file);
});
const EMPTY: TargetCreate = { client: "", environment: "dev", host: "", port: 5432, database: "", username: "", password: "" };

/** A v0 de um escopo: o dump mais recente registrado e o botão de subir outro. */
function V0Row({ scope, v0, busy, onUpload }: {
  scope: ScopeItem; v0: Baseline | undefined; busy: boolean; onUpload: (scope: string, file: File) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <tr>
      <td><code>{scope.scope}</code>{scope.scope === "whitelabel" && <span className="muted small"> · todos os clientes</span>}</td>
      <td>
        {v0 ? <span title={v0.commit_sha}>
          <span className="badge ok">v0</span> <span className="small">{fmtTime(v0.created_at)}{v0.created_by && ` · ${v0.created_by}`}
            {` · ${(v0.size_bytes / 1024 / 1024).toFixed(1)} MB`}</span></span>
          : <span className="muted small">sem v0: usa a baseline padrão</span>}
      </td>
      <td className="muted small">{scope.schema_ready ? "schema lido" : "lendo o schema…"}</td>
      <td style={{ textAlign: "right" }}>
        <input ref={input} type="file" accept=".sql,text/plain" hidden aria-label={`Dump de ${scope.scope}`}
          onChange={(e) => { const f = e.target.files?.[0]; if (f) onUpload(scope.scope, f); e.target.value = ""; }} />
        <button type="button" disabled={busy} onClick={() => input.current?.click()}>{v0 ? "Trocar a v0" : "Subir a v0"}</button>
      </td>
    </tr>
  );
}

/**
 * Gestão > Bancos. Em cima, a v0 de cada escopo (`whitelabel` e cada cliente): o dump só de schema que é o ponto de
 * partida do editor e dos checks. A de um cliente é o dump de prod dele e vale para os três ambientes. Embaixo, os
 * bancos de destino: onde as versões são aplicadas no deploy. A senha é cifrada no servidor e nunca volta para a tela.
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
  // Depois de subir uma v0, o runner relê o schema do escopo: atualiza até ficar pronto.
  useEffect(() => {
    if (!scopes?.some((s) => !s.schema_ready)) return;
    const t = setTimeout(() => void load(), 3000);
    return () => clearTimeout(t);
  }, [scopes, load]);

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

  const upload = (scope: string, file: File) =>
    void run(async () => api.setBaseline(scope, await readText(file)), `v0 de ${scope} registrada: o schema do escopo vai ser relido.`);

  const set = (k: keyof TargetCreate) => (e: { target: { value: string } }) =>
    setForm({ ...form, [k]: k === "port" ? Number(e.target.value) : e.target.value });
  const current = (scope: string) => v0s.find((b) => b.scope === scope);   // a lista vem da mais nova para a mais antiga

  return (
    <section className="stack" style={{ gap: 16 }} aria-label="Bancos de destino">
      <div className="stack" style={{ gap: 4 }}>
        <h1>Bancos</h1>
        <span className="muted small">
          O escopo de uma requisição é <code>whitelabel</code> (vale para todos os clientes) ou um cliente. O schema do
          editor e os checks partem da v0 do escopo mais as versões que valem para ele. Os bancos são só destino de
          deploy: a versão vai de dev para stg e prod, nessa ordem.
        </span>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

      <section className="panel" aria-label="v0 dos escopos">
        <h2 style={{ margin: 0 }}>v0 dos escopos</h2>
        <span className="muted small">
          O dump só de schema, em SQL puro (<code>pg_dump --schema-only --no-owner --no-privileges -Fp</code>). Do cliente,
          use o dump de prod: ele vale para os três ambientes. Um cliente aparece aqui quando tem um banco cadastrado.
        </span>
        {!scopes ? <p className="muted">Carregando…</p> : (
          <div style={{ overflowX: "auto" }}>
            <table className="bancos-table">
              <thead><tr><th>Escopo</th><th>v0</th><th>Schema</th><th /></tr></thead>
              <tbody>{scopes.map((s) => <V0Row key={s.scope} scope={s} v0={current(s.scope)} busy={saving} onUpload={upload} />)}</tbody>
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
