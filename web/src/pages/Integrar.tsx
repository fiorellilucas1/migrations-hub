import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useSession } from "../session";
import type { ApiToken, ApiTokenCreated, DiscordLink } from "../types";
import { useJiraStatus } from "../components/jira/JiraBits";

type Client = "claude" | "cursor" | "vscode";
const CLIENTS: { id: Client; label: string }[] = [
  { id: "claude", label: "Claude Code" },
  { id: "cursor", label: "Cursor" },
  { id: "vscode", label: "VS Code" },
];
const VALIDITY: { days: number | null; label: string }[] = [
  { days: 30, label: "30 dias" }, { days: 90, label: "90 dias" }, { days: 365, label: "1 ano" }, { days: null, label: "sem validade" },
];
const PLACEHOLDER = "<sua-chave>";
const POLL_MS = 4000;

const fmt = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleString("pt-BR", { dateStyle: "short", timeStyle: "short" }) : "—");

/** O que a pessoa cola em cada ferramenta: o endereço do MCP do hub e a chave dela. */
function configFor(client: Client, url: string, token: string): { label: string; text: string }[] {
  const auth = `Bearer ${token}`;
  if (client === "claude") return [
    { label: "Cole no terminal: conecta o Claude Code ao hub e instala o plugin (as regras do time e o comando /hub-req)",
      text: `claude mcp add --transport http --scope user hub-migrations ${url} --header "Authorization: ${auth}"`
        + " && claude plugin marketplace add fiorellilucas1/migrations-hub"
        + " && claude plugin install hub-migrations@migrations-hub" },
  ];
  if (client === "cursor") return [
    { label: "Em ~/.cursor/mcp.json", text: JSON.stringify({ mcpServers: { "hub-migrations": { url, headers: { Authorization: auth } } } }, null, 2) },
  ];
  return [
    { label: "Em .vscode/mcp.json (ou nas configurações de usuário, em mcp.servers)",
      text: JSON.stringify({ servers: { "hub-migrations": { type: "http", url, headers: { Authorization: auth } } } }, null, 2) },
  ];
}

function Copy({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="cmd">
      <pre aria-label={label}>{text}</pre>
      <button type="button" onClick={() => { void navigator.clipboard?.writeText(text); setDone(true); setTimeout(() => setDone(false), 1500); }}>
        {done ? "Copiado" : "Copiar"}
      </button>
    </div>
  );
}

const DISCORD_RESULT: Record<string, { ok: boolean; text: string }> = {
  ok: { ok: true, text: "Discord vinculado. Os avisos das suas requisições chegam por DM." },
  cancelado: { ok: false, text: "Vínculo cancelado no Discord." },
  em_uso: { ok: false, text: "Essa conta do Discord já está vinculada a outra pessoa do hub." },
  state: { ok: false, text: "O vínculo expirou ou não começou por aqui. Tente de novo." },
  erro: { ok: false, text: "O Discord não respondeu. Tente de novo." },
};

type Tab = "discord" | "jira" | "ia";

/**
 * Integrações em abas, como a Gestão: Discord e Jira (todo mundo) e Integrar a IA (quem pode criar requisições).
 * A aba aberta fica na URL (?aba=jira, ?aba=ia) para dar para mandar o link direto; a volta do Discord cai na aba Discord e a do Jira na aba Jira.
 */
export function Integrar() {
  const { me } = useSession();
  const [params, setParams] = useSearchParams();
  const aba = params.get("aba");
  const tab: Tab = aba === "ia" && me?.can_create ? "ia" : aba === "jira" ? "jira" : "discord";
  const pick = (t: Tab) => setParams(t === "discord" ? {} : { aba: t }, { replace: true });
  return (
    <div className="integrar">
      <div className="page-tabs" role="tablist" aria-label="Integrações">
        <button type="button" role="tab" aria-selected={tab === "discord"} onClick={() => pick("discord")}>
          <img className="tab-icon" src="/discord.png" alt="" />Discord
        </button>
        <button type="button" role="tab" aria-selected={tab === "jira"} onClick={() => pick("jira")}>
          <img className="tab-icon" src="/jira.svg" alt="" />Jira
        </button>
        {me?.can_create && (
          <button type="button" role="tab" aria-selected={tab === "ia"} onClick={() => pick("ia")}>
            Integrar a IA<span className="tab-icon ai" aria-hidden="true" />
          </button>
        )}
      </div>
      <div className="stack" style={{ gap: 16 }}>
        <div className="page-head">
          <h1>Integrações</h1>
          <span className="muted">Conecte o hub às ferramentas que você já usa.</span>
        </div>
        {tab === "ia" ? <ClaudeIntegration /> : tab === "jira" ? <JiraIntegration /> : <DiscordIntegration />}
      </div>
    </div>
  );
}

const JIRA_RESULT: Record<string, { ok: boolean; text: string }> = {
  ok: { ok: true, text: "Jira conectado. Já dá para buscar as suas demandas na Nova requisição." },
  cancelado: { ok: false, text: "Conexão cancelada na Atlassian." },
  sem_acesso: { ok: false, text: "Essa conta da Atlassian não tem acesso ao Jira da FENG. Entre com a conta da empresa." },
  state: { ok: false, text: "A conexão expirou ou não começou por aqui. Tente de novo." },
  erro: { ok: false, text: "A Atlassian não respondeu. Tente de novo." },
};

/** Jira: conecta a conta da pessoa, para buscar e vincular a demanda de cada requisição. */
function JiraIntegration() {
  const { me } = useSession();
  const [params, setParams] = useSearchParams();
  const { status, reload } = useJiraStatus();
  const [error, setError] = useState<string | null>(null);
  const result = JIRA_RESULT[params.get("jira") ?? ""];

  async function unlink() {
    if (!window.confirm("Desconectar o Jira? Para vincular demandas, você vai precisar conectar de novo.")) return;
    setError(null); setParams({ aba: "jira" }, { replace: true });
    try { await api.unlinkJira(); reload(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <section className="panel integration-card" aria-label="Jira">
      <img src="/jira.svg" alt="" />
      <div className="stack" style={{ minWidth: 0 }}>
        <div className="stack" style={{ gap: 4 }}>
          <h2 style={{ margin: 0 }}>Demandas do Jira</h2>
          <span className="muted">
            Toda requisição nova vem de uma demanda do Jira. Com a sua conta conectada, você busca pelo título e vê as
            demandas que estão com você na hora de criar a requisição. O hub só lê o Jira, com o que a sua conta enxerga.
          </span>
        </div>
        {result && <div className={`alert ${result.ok ? "ok" : "bad"}`} role="status">{result.text}</div>}
        {error && <div className="alert bad" role="alert">{error}</div>}
        {status === null ? <span className="muted">Carregando…</span> : !status.can_connect ? (
          <span className="muted small">A conexão com o Jira ainda não está configurada neste hub. Fale com quem administra o hub.</span>
        ) : me?.impersonated_by ? (
          <span className="muted small">Volte a ser você mesmo para conectar ou desconectar o Jira.</span>
        ) : status.connected && status.account ? (
          <>
            <div className="row" style={{ alignItems: "center" }}>
              <span className="badge ok" role="status">
                ✓ Conectado como {status.account.name}{status.account.email ? ` (${status.account.email})` : ""}
              </span>
              <button type="button" className="danger" onClick={() => void unlink()}>Desconectar</button>
            </div>
            <span className="muted small">Conectado em {fmt(status.account.linked_at)}.</span>
          </>
        ) : (
          <>
            <div><a className="button primary" href={api.jiraLinkUrl}>Conectar Jira</a></div>
            <span className="muted small">Você entra com a conta da Atlassian da empresa e volta para cá.</span>
          </>
        )}
      </div>
    </section>
  );
}

/** Discord: vincula a conta da pessoa para os avisos por DM das requisições dela. */
function DiscordIntegration() {
  const { me } = useSession();
  const [params, setParams] = useSearchParams();
  const [link, setLink] = useState<DiscordLink | null>(null);
  const [error, setError] = useState<string | null>(null);
  const result = DISCORD_RESULT[params.get("discord") ?? ""];

  const load = useCallback(() => api.myDiscord().then(setLink).catch((e) => setError((e as Error).message)), []);
  useEffect(() => { void load(); }, [load]);

  async function unlink() {
    if (!window.confirm("Desvincular o Discord? Você para de receber os avisos por DM.")) return;
    setError(null); setParams({}, { replace: true });
    try { await api.unlinkDiscord(); await load(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <section className="panel integration-card" aria-label="Discord">
      <img src="/discord.png" alt="" />
      <div className="stack" style={{ minWidth: 0 }}>
        <div className="stack" style={{ gap: 4 }}>
          <h2 style={{ margin: 0 }}>Avisos no Discord</h2>
          <span className="muted">
            Receba por DM quando suas requisições mudam de status: entraram na Fila do DBA, foram aprovadas ou reprovadas,
            deram erro na geração ou receberam merge.
          </span>
        </div>
        {result && <div className={`alert ${result.ok ? "ok" : "bad"}`} role="status">{result.text}</div>}
        {error && <div className="alert bad" role="alert">{error}</div>}
        {link === null ? <span className="muted">Carregando…</span> : !link.configured ? (
          <span className="muted small">O vínculo com o Discord ainda não está configurado neste hub. Fale com quem administra o hub.</span>
        ) : me?.impersonated_by ? (
          <span className="muted small">Volte a ser você mesmo para vincular ou desvincular o Discord.</span>
        ) : link.linked ? (
          <>
            <div className="row" style={{ alignItems: "center" }}>
              <span className="badge ok" role="status">✓ Vinculado como {link.username}</span>
              <button type="button" className="danger" onClick={() => void unlink()}>Desvincular</button>
            </div>
            <span className="muted small">
              Vinculado em {fmt(link.linked_at)}. Se o Discord bloquear as DMs do servidor, o bot avisa no canal só que tentou
              falar com você.
            </span>
          </>
        ) : (
          <>
            <div><a className="button primary" href={api.discordLinkUrl}>Vincular Discord</a></div>
            <span className="muted small">Você autoriza no Discord e volta para cá. O hub só lê o seu nome de usuário.</span>
          </>
        )}
      </div>
    </section>
  );
}

/**
 * Integrar ao Claude: gera a chave pessoal do MCP e mostra o que colar em cada ferramenta, já com a chave.
 * A chave aparece uma vez só. Quando a primeira chamada chega ao hub, a página mostra "Conectado".
 */
function ClaudeIntegration() {
  const { me } = useSession();
  const [tokens, setTokens] = useState<ApiToken[] | null>(null);
  const [name, setName] = useState("claude-code");
  const [days, setDays] = useState<number | null>(90);
  const [created, setCreated] = useState<ApiTokenCreated | null>(null);
  const [client, setClient] = useState<Client>("claude");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const url = `${window.location.origin}/api/v1/mcp`;

  const load = useCallback(() => api.myTokens().then((r) => setTokens(r.items)).catch((e) => setError((e as Error).message)), []);
  useEffect(() => { void load(); }, [load]);

  const current = created && tokens?.find((t) => t.id === created.id);
  const connected = !!current?.last_used_at;
  // Depois de gerar, confere de tempos em tempos se a primeira chamada já chegou.
  useEffect(() => {
    if (!created || connected) return;
    const t = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(t);
  }, [created, connected, load]);

  async function generate() {
    setBusy(true); setError(null);
    try { setCreated(await api.createToken(name.trim() || "claude-code", days)); await load(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }
  async function revoke(t: ApiToken) {
    if (!window.confirm(`Desconectar "${t.name}" (${t.token_prefix}…)? A ferramenta que usa essa chave para de funcionar.`)) return;
    try { await api.revokeToken(t.id); if (created?.id === t.id) setCreated(null); await load(); }
    catch (e) { setError((e as Error).message); }
  }

  const token = created?.token ?? PLACEHOLDER;
  return (
    <>
      <div className="stack" style={{ gap: 4 }}>
        <h2 style={{ margin: 0 }}>Peça migrations em linguagem natural</h2>
        <span className="muted">
          No Claude Code (ou no Cursor e no VS Code), a IA consulta o schema, monta a requisição, mostra a prévia e cria
          no seu nome. Ela não aprova, não fecha versão nem faz deploy: a requisição segue o
          fluxo normal, com o selo <span className="badge ai">via IA</span>.
        </span>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}

      <section className="panel">
        <ol className="steps">
          <li className={`step ${created ? "done" : ""}`}>
            <span className="step-n">1</span>
            <div className="stack">
              <h2 style={{ margin: 0 }}>Gerar a sua chave</h2>
              {!created ? (
                <div className="row" style={{ alignItems: "flex-end" }}>
                  <label>Nome (onde vai usar)<input aria-label="Nome da chave" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} /></label>
                  <label>Validade
                    <select aria-label="Validade da chave" value={days ?? ""} onChange={(e) => setDays(e.target.value ? Number(e.target.value) : null)}>
                      {VALIDITY.map((v) => <option key={v.label} value={v.days ?? ""}>{v.label}</option>)}
                    </select>
                  </label>
                  <button className="primary" type="button" disabled={busy || !me?.can_create} onClick={() => void generate()}>Gerar chave</button>
                </div>
              ) : (
                <div className="secret" role="status">
                  <strong>Chave "{created.name}" gerada. Ela aparece só agora: os comandos abaixo já estão com ela.</strong>
                  <Copy label="Chave gerada" text={created.token} />
                  <span className="muted small">Não mande a chave por chat. Se ela vazar, desconecte abaixo e gere outra.</span>
                </div>
              )}
              {!me?.can_create && <span className="muted small">Você precisa da permissão de criar requisições. Peça a um gestor.</span>}
            </div>
          </li>

          <li className="step">
            <span className="step-n">2</span>
            <div className="stack">
              <h2 style={{ margin: 0 }}>Conectar a ferramenta</h2>
              {client === "claude" && (
                <span className="muted small">
                  Um comando só, uma vez por computador. Depois, use no <strong>Claude Code</strong>: no terminal
                  (<code>claude</code>) ou na aba <strong>Code</strong> do app. A aba de chat do Claude não enxerga o hub.
                </span>
              )}
              <div className="segmented" role="tablist" aria-label="Ferramenta">
                {CLIENTS.map((c) => (
                  <label key={c.id} className={client === c.id ? "on" : ""}>
                    <input type="radio" name="client" checked={client === c.id} onChange={() => setClient(c.id)} /> {c.label}
                  </label>
                ))}
              </div>
              {configFor(client, url, token).map((c) => (
                <div key={c.label} className="stack" style={{ gap: 4 }}>
                  <span className="small">{c.label}</span>
                  <Copy label={c.label} text={c.text} />
                </div>
              ))}
              {!created && <span className="muted small">Gere a chave no passo 1 para os comandos virem com ela no lugar de {PLACEHOLDER}.</span>}
            </div>
          </li>

          <li className={`step ${connected ? "done" : ""}`}>
            <span className="step-n">3</span>
            <div className="stack">
              <h2 style={{ margin: 0 }}>Testar</h2>
              <span>No Claude Code, peça: <em>"use a ferramenta listar_escopos do hub-migrations"</em>.</span>
              {created && (connected
                ? <span className="badge ok" role="status">✓ Conectado como {me?.github_login}</span>
                : <span className="muted small" role="status">Esperando a primeira chamada…</span>)}
              <span className="muted small">
                Depois é só pedir, por exemplo: <em>/hub-req adiciona uma coluna telefone varchar(20) opcional em iam.member</em>.
              </span>
            </div>
          </li>
        </ol>
      </section>

      <section className="panel" aria-label="Conexões ativas">
        <h2 style={{ margin: 0 }}>Conexões ativas</h2>
        {tokens === null ? <span className="muted">Carregando…</span> : tokens.length === 0 ? (
          <span className="muted">Nenhuma chave ativa.</span>
        ) : (
          <table>
            <thead><tr><th>Nome</th><th>Chave</th><th>Criada</th><th>Último uso</th><th>Expira</th><th /></tr></thead>
            <tbody>
              {tokens.map((t) => (
                <tr key={t.id}>
                  <td>{t.name}</td>
                  <td><code>{t.token_prefix}…</code></td>
                  <td>{fmt(t.created_at)}</td>
                  <td>{t.last_used_at ? fmt(t.last_used_at) : <span className="muted">nunca</span>}</td>
                  <td>{t.expires_at ? fmt(t.expires_at) : "nunca"}</td>
                  <td><button type="button" className="danger" onClick={() => void revoke(t)}>Desconectar</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
