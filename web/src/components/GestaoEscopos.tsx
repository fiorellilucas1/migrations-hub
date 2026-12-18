import { useCallback, useEffect, useState, type FormEvent } from "react";
import { SkeletonRows } from "./Skeleton";
import { api } from "../api";
import type { ScopeAdmin, TargetAdmin, TargetCreate } from "../types";
import { fmtTime } from "./CheckRunView";

const ENVS = ["dev", "stg", "prod"] as const;
type BankForm = Omit<TargetCreate, "client">;
const EMPTY_BANK: BankForm = { environment: "dev", host: "", port: 5432, database: "", username: "", password: "" };

/** O conteúdo do arquivo como texto (FileReader: funciona em todo navegador). */
const readText = (file: File) => new Promise<string>((resolve, reject) => {
  const r = new FileReader();
  r.onload = () => resolve(String(r.result));
  r.onerror = () => reject(new Error(`Não deu para ler o arquivo ${file.name}.`));
  r.readAsText(file);
});

/** Formulário de banco (cadastrar num escopo ou editar). Na edição, o ambiente não muda e a senha vazia mantém a atual. */
function BankFields({ form, set, editing }: {
  form: BankForm; set: (k: keyof BankForm) => (e: { target: { value: string } }) => void; editing: boolean;
}) {
  return (
    <div className="bancos-form">
      <label>Ambiente<select aria-label="Ambiente" value={form.environment} onChange={set("environment")} disabled={editing}>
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
  );
}

/**
 * Gestão > Escopos. O gestor cadastra o escopo (`whitelabel` ou um cliente) com a v0 dele, num passo só, e depois os
 * bancos do escopo. A v0 é fixa: não há como trocar. Os bancos recebem as versões do whitelabel e as do escopo no
 * deploy (de dev para stg e prod). A senha é cifrada no servidor e nunca volta para a tela.
 */
export function GestaoEscopos() {
  const [scopes, setScopes] = useState<ScopeAdmin[] | null>(null);
  const [banks, setBanks] = useState<TargetAdmin[]>([]);
  const [name, setName] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [adding, setAdding] = useState<string | null>(null);          // escopo com o formulário de banco aberto
  const [editing, setEditing] = useState<TargetAdmin | null>(null);
  const [form, setForm] = useState<BankForm>(EMPTY_BANK);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(() => Promise.all([api.listScopeAdmin(), api.listTargetAdmin()])
    .then(([s, t]) => { setScopes(s.items); setBanks(t.items); })
    .catch((e) => setError((e as Error).message)), []);
  useEffect(() => { void load(); }, [load]);

  async function run(fn: () => Promise<unknown>, ok: string) {
    setError(null); setNotice(null); setSaving(true);
    try { await fn(); setNotice(ok); await load(); return true; }
    catch (e) { setError((e as Error).message); return false; }
    finally { setSaving(false); }
  }

  async function createScope(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    const n = name;
    if (await run(async () => api.createScope(n, await readText(file)), `Escopo ${n} cadastrado, com a v0. Agora cadastre os bancos dele.`)) {
      setName(""); setFile(null); setAdding(n);
    }
  }

  async function saveBank(e: FormEvent, scope: string) {
    e.preventDefault();
    if (editing) {
      const body = { host: form.host, port: form.port, database: form.database, username: form.username,
        ...(form.password ? { password: form.password } : {}) };
      if (await run(() => api.updateTarget(editing.id, body), `Banco ${editing.client}/${editing.environment} atualizado.`)) close();
    } else if (await run(() => api.createTarget({ ...form, client: scope }), `Banco ${scope}/${form.environment} cadastrado.`)) {
      close();
    }
  }

  function close() { setAdding(null); setEditing(null); setForm(EMPTY_BANK); }
  function edit(t: TargetAdmin) {
    setAdding(t.client); setEditing(t);
    setForm({ environment: t.environment, host: t.host ?? "", port: t.port ?? 5432, database: t.database ?? "",
      username: t.username ?? "", password: "" });
  }
  const set = (k: keyof BankForm) => (e: { target: { value: string } }) =>
    setForm({ ...form, [k]: k === "port" ? Number(e.target.value) : e.target.value });

  return (
    <section className="stack gestao" style={{ gap: 16 }} aria-label="Escopos">
      <div className="row spread gestao-head"><div className="stack" style={{ gap: 4 }}>
        <h1>Escopos</h1>
        <span className="muted small" style={{ maxWidth: "78ch" }}>
          O escopo de uma requisição é <code>whitelabel</code> (vale para todos os clientes) ou um cliente. Cadastre o
          escopo com a v0 dele (o schema de partida do editor e dos checks, fixo) e depois os bancos do escopo, que
          recebem as versões no deploy (de dev para stg e prod).
        </span>
      </div></div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

      <form className="panel stack" onSubmit={createScope} aria-label="Novo escopo">
        <h2 style={{ margin: 0 }}>Novo escopo</h2>
        <div className="bancos-form">
          <label>Nome<input aria-label="Nome do escopo" className="mono" value={name} onChange={(e) => setName(e.target.value)}
            pattern="[a-z0-9_-]+" title="minúsculas, números, _ e -" required placeholder="flamengo ou whitelabel" /></label>
          <label className="wide">v0 (dump só de schema, .sql)<input aria-label="Arquivo da v0" type="file" accept=".sql,text/plain"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
        </div>
        <span className="muted small">
          <code>pg_dump --schema-only --no-owner --no-privileges -Fp</code>. Do cliente, use o dump de prod: ele vale para os
          três ambientes. Depois de cadastrada, a v0 não muda.
        </span>
        <div className="row"><button type="submit" className="primary" disabled={saving || !file}>Cadastrar escopo</button></div>
      </form>

      {!scopes ? <SkeletonRows rows={4} /> : !scopes.length ? <p className="muted">Nenhum escopo cadastrado.</p>
        : scopes.map((s) => {
          const mine = banks.filter((t) => t.client === s.name);
          return (
            <section key={s.name} className="panel stack" aria-label={`Escopo ${s.name}`}>
              <div className="row" style={{ gap: 8, alignItems: "baseline" }}>
                <h2 style={{ margin: 0 }}><code>{s.name}</code></h2>
                {s.name === "whitelabel" && <span className="muted small">vale para todos os clientes</span>}
                <span style={{ marginLeft: "auto" }} className="small">
                  {s.v0 ? <span title={s.v0.commit_sha}><span className="badge ok">v0 fixa</span>{" "}
                    {fmtTime(s.v0.created_at)}{s.v0.created_by && ` · ${s.v0.created_by}`}</span>
                    : <span className="badge warn">sem v0</span>}
                </span>
              </div>
              {mine.length > 0 && (
                <div style={{ overflowX: "auto" }}>
                  <table className="bancos-table">
                    <thead><tr><th>Ambiente</th><th>Conexão</th><th /></tr></thead>
                    <tbody>
                      {mine.map((t) => (
                        <tr key={t.id} className={t.is_active ? undefined : "inactive"}>
                          <td><code>{t.environment}</code>{!t.is_active && <span className="badge"> desativado</span>}</td>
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
              {adding === s.name ? (
                <form className="stack" onSubmit={(e) => void saveBank(e, s.name)} aria-label={editing ? "Editar banco" : `Cadastrar banco em ${s.name}`}>
                  <strong className="small">{editing ? `Editar ${editing.client}/${editing.environment}` : `Banco em ${s.name}`}</strong>
                  <BankFields form={form} set={set} editing={!!editing} />
                  <span className="muted small">O deploy precisa de um usuário que altere o schema. O servidor só conecta nos
                    host:porta liberados em <code>HUB_TARGET_ALLOWED</code>.</span>
                  <div className="row">
                    <button type="submit" className="primary" disabled={saving}>{editing ? "Salvar" : "Cadastrar banco"}</button>
                    <button type="button" onClick={close}>Cancelar</button>
                  </div>
                </form>
              ) : (
                <div className="row"><button type="button" onClick={() => { close(); setAdding(s.name); }}>+ Banco</button></div>
              )}
            </section>
          );
        })}
    </section>
  );
}
