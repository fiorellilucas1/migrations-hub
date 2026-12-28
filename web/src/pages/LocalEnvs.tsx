import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api";
import { CopyButton, SqlBlock } from "../components/Code";
import type { Prefill } from "../components/guided/RequestBuilder";
import { Icon } from "../components/Icon";
import { SHARED } from "../scope";
import { useSession } from "../session";
import { timeAgo } from "../time";
import type { Local, LocalAction, LocalContents, LocalEnv, LocalKey, LocalMirrors, LocalOption, LocalVersion } from "../types";

/*
 * Ambientes locais: containers Postgres no PC de quem está usando, criados pelo agente local (pasta agent/), que busca
 * os pedidos no hub. Aqui só se pede e se acompanha: a página nunca fala com o Docker.
 */

const FAST_MS = 2_000;   // esperando o agente ou com pedido em andamento
const SLOW_MS = 5_000;

const BUSY: LocalEnv["status"][] = ["creating", "recreating", "updating", "checking", "starting", "stopping", "removing"];
const isBusy = (e: LocalEnv) => BUSY.includes(e.status);
const mirrorLabel = (m: LocalMirrors) => (m === "latest" ? "última" : `como ${m}`);
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
export const envUrl = (e: LocalEnv) => `postgresql://postgres:postgres@127.0.0.1:${e.port}/${e.database}`;
/** Para DataGrip, DBeaver e afins, que não aceitam a URL do psql. */
export const envJdbc = (e: LocalEnv) => `jdbc:postgresql://127.0.0.1:${e.port}/${e.database}?user=postgres&password=postgres`;

/**
 * O comando que liga o agente, numa linha só para colar em qualquer terminal. Com o hub em localhost, o container não
 * chegaria nele: no Linux ele usa a rede do PC; no Docker Desktop, o nome que aponta para o PC.
 */
export function agentCommand(k: LocalKey, origin: string, linux: boolean): string {
  const url = new URL(k.hub_url ?? origin);
  const local = ["localhost", "127.0.0.1"].includes(url.hostname);
  if (local && !linux) url.hostname = "host.docker.internal";
  // Imagem de registro: sem o --pull, o Docker reaproveitaria para sempre a primeira que baixou.
  const pull = k.image.includes("/") && "--pull always";
  return ["docker run -d --name hub-agente --restart unless-stopped", pull, local && linux && "--network host",
    "-v /var/run/docker.sock:/var/run/docker.sock", `-e HUB_URL=${url.href.replace(/\/$/, "")}`, `-e HUB_TOKEN=${k.key}`, k.image]
    .filter(Boolean).join(" ");
}

export function LocalEnvs() {
  const [data, setData] = useState<Local | null>(null);
  const [options, setOptions] = useState<LocalOption[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [connecting, setConnecting] = useState(false);

  const load = useCallback(() => api.local().then((d) => { setData(d); setError(null); }).catch((e) => setError((e as Error).message)), []);
  const connected = !!data?.agent.connected;
  const fast = connecting || !data?.agent.last_seen_at || !!data?.envs.some(isBusy);
  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    const t = setInterval(() => { if (!document.hidden) void load(); }, fast ? FAST_MS : SLOW_MS);
    return () => clearInterval(t);
  }, [load, fast]);
  // As versões mudam com deploys e aprovações: relê junto com a conexão do agente.
  useEffect(() => { if (connected) { setConnecting(false); api.localOptions().then((r) => setOptions(r.items)).catch(() => {}); } }, [connected]);

  async function ask(call: () => Promise<unknown>): Promise<void> {
    let failed: string | null = null;
    try { await call(); } catch (e) { failed = (e as Error).message; }
    await load();
    if (failed) setError(failed);
  }

  if (!data) return <><Head sub="" />{error && <div className="alert bad" role="alert">{error}</div>}</>;
  if (connecting || !data.agent.last_seen_at) {
    return (
      <>
        <Head sub={data.envs.length ? "Conecte o PC de novo para ver os containers" : "Nenhum PC conectado ainda"} />
        {error && <div className="alert bad" role="alert">{error}</div>}
        <Connect again={connecting || !!data.envs.length} onKey={() => void load()} />
      </>
    );
  }
  const { envs, agent } = data;
  const count = (f: (e: LocalEnv) => boolean) => envs.filter(f).length;
  const creating = count((e) => e.status === "creating"), failed = count((e) => e.status === "failed"), behind = count((e) => e.behind > 0);
  const summary = [`${count((e) => e.status === "running")} de ${envs.length} rodando`,
    creating && plural(creating, "sendo criado", "sendo criados"), failed && plural(failed, "falhou", "falharam"),
    behind && plural(behind, "desatualizado", "desatualizados")].filter(Boolean).join(", ");

  return (
    <>
      <Head sub={!connected ? `Sem contato com o seu PC ${timeAgo(agent.last_seen_at)}` : envs.length ? summary : "Nenhum container ainda"} />
      {error && <div className="alert bad" role="alert">{error}</div>}
      {!connected && (
        <section className="alert warn le-off" role="alert">
          <div>
            <strong>Agente desconectado</strong>
            <span>Veja se o Docker está aberto. Se estiver, rode <code>docker start hub-agente</code>. Seus bancos continuam como estavam.</span>
          </div>
          <div className="row">
            <Copy text="docker start hub-agente" label="Copiar comando" />
            <button type="button" onClick={() => setConnecting(true)}>Conectar de novo</button>
          </div>
        </section>
      )}
      <CreateBar options={options} disabled={!connected} onCreate={(scope, mirrors) => ask(() => api.createLocalEnv(scope, mirrors))} />
      <section className="panel list" aria-label="Containers">
        <div className="le-top muted">
          <span>{plural(envs.length, "container", "containers")}</span>
          <span className="row">
            {connected ? "agente conectado" : `visto por último às ${new Date(agent.last_seen_at!).toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" })}`}
            {connected && <button type="button" className="linklike small" onClick={() => {
              if (window.confirm("Desconectar este PC? A chave do agente deixa de valer. Os containers ficam no seu Docker.")) void ask(api.deleteLocalKey);
            }}>Desconectar</button>}
          </span>
        </div>
        {envs.length ? (
          <ul className="le-list">{envs.map((e) => <Row key={e.id} e={e} connected={connected} ask={ask} />)}</ul>
        ) : <p className="muted list-empty">Escolha um escopo e uma versão acima para criar o primeiro.</p>}
      </section>
    </>
  );
}

const Head = ({ sub }: { sub: string }) => <div className="page-title"><div><h1>Ambientes locais</h1><p>{sub}</p></div></div>;

/** Botão comum de copiar, que diz se copiou. */
function Copy({ text, label, className }: { text: string; label: string; className?: string }) {
  const [state, setState] = useState("");
  useEffect(() => {
    if (!state) return;
    const t = setTimeout(() => setState(""), 1500);
    return () => clearTimeout(t);
  }, [state]);
  return (
    <button type="button" className={className} onClick={() => {
      if (!navigator.clipboard) { setState("Não copiou"); return; }
      navigator.clipboard.writeText(text).then(() => setState("Copiado"), () => setState("Não copiou"));
    }}>{state || label}</button>
  );
}

function Connect({ again, onKey }: { again: boolean; onKey: () => void }) {
  const [key, setKey] = useState<LocalKey | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function generate() {
    setBusy(true); setError(null);
    try { setKey(await api.createLocalKey()); onKey(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const command = key && agentCommand(key, window.location.origin, /linux/i.test(navigator.userAgent));
  return (
    <section className="panel le-connect" aria-label="Conectar este PC">
      <div>
        <h2>Conectar este PC</h2>
        <span className="muted">O agente roda no seu Docker e cria os bancos quando você pede aqui. Você faz isto uma vez.</span>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      <div className="le-step">
        <span className="le-num">1</span>
        <div>
          <div className="row spread">
            <h3>Rode no terminal</h3>
            {command ? <Copy text={command} label="Copiar comando" className="primary" />
              : <button type="button" className="primary" disabled={busy} onClick={() => void generate()}>Gerar o comando</button>}
          </div>
          {again && command && <span className="muted small">Se este PC já teve o agente, rode antes <code>docker rm -f hub-agente</code>.</span>}
          {command && <pre className="code le-cmd">{command}</pre>}
          <span className="muted small">{command
            ? "O comando leva a sua chave, que aparece só agora. Não mande para ninguém."
            : "O comando já sai com uma chave só sua. Gerar outro invalida o anterior."}</span>
        </div>
      </div>
      <div className="le-step">
        <span className="le-num">2</span>
        <div>
          <h3>Espere conectar</h3>
          <span className="muted" role="status">{command ? "Aguardando o agente. Esta tela abre sozinha quando ele responder." : "Primeiro gere e rode o comando."}</span>
        </div>
      </div>
      <p className="alert warn">
        O comando dá ao agente acesso ao seu Docker. Ele só aceita criar, recriar, atualizar, comparar, iniciar, parar e apagar, e só mexe nos containers que ele mesmo criou.
      </p>
    </section>
  );
}

function Versions({ items, label }: { items: LocalVersion[]; label: string }) {
  return (
    <ol className="le-versions" aria-label={label}>
      {items.map((v) => (
        <li key={v.migration_id}>
          <strong className={`mono ${v.scope === SHARED ? "" : "own"}`}>{v.label}</strong>
          <span>{v.title}</span>
          <Link to={`/requests/${v.request_id}`} className="small" aria-label={`Requisição ${v.request_id}`}>#{v.request_id}</Link>
        </li>
      ))}
    </ol>
  );
}

const day = (iso: string) => new Date(iso).toLocaleDateString("pt-BR");
const Baseline = ({ scope, at }: { scope: string; at: string | null }) =>
  <p className="muted small">Por baixo, a v0 do {scope}{at ? `, cadastrada em ${day(at)}` : ""}.</p>;

/** Conteúdo buscado de novo quando `key` muda; o anterior fica na tela enquanto isso. */
function useContents(key: string, fetch: () => Promise<LocalContents>) {
  const [data, setData] = useState<LocalContents | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    fetch().then((d) => { if (live) { setData(d); setError(null); } }).catch((e) => { if (live) setError((e as Error).message); });
    return () => { live = false; };
  }, [key]);
  return { data, error };
}

/** Antes de criar: a v0 e as versões que vão entrar. */
function Preview({ scope, mirrors, version }: { scope: string; mirrors: LocalMirrors; version: string }) {
  const { data, error } = useContents(`${scope} ${mirrors} ${version}`, () => api.localPreview(scope, mirrors));
  if (error) return <div className="alert bad" role="alert">{error}</div>;
  if (!data) return null;
  return (
    <details className="le-preview">
      <summary>Vai entrar: a v0 do {scope}{data.missing.length ? ` e ${plural(data.missing.length, "versão", "versões")}` : ", ainda sem versões"}</summary>
      {!!data.missing.length && <Versions items={data.missing} label="Versões que vão entrar" />}
      <Baseline scope={scope} at={data.baseline_at} />
    </details>
  );
}

/** O container aberto: como conectar, o que falta e o que já entrou (do mais novo para o mais antigo). */
function Detail({ e, off, onUpdate, onCheck, onRecreate }: {
  e: LocalEnv; off: boolean; onUpdate: () => void; onCheck: () => void; onRecreate: () => void;
}) {
  const { data, error } = useContents(`${e.id} ${e.version} ${e.behind} ${e.status}`, () => api.localEnvVersions(e.id));
  if (error) return <div className="alert bad" role="alert">{error}</div>;
  if (!data) return <p className="muted">Carregando…</p>;
  const n = data.missing.length, psql = `psql "${envUrl(e)}"`;
  return (
    <div className="le-detail">
      {e.port && <section><h3>Conectar</h3><div className="code-box"><pre className="code">{psql}</pre><CopyButton text={psql} label="Copiar o comando psql" /></div></section>}
      {!!n && (
        <section>
          <h3>{n === 1 ? "Falta 1 versão" : `Faltam ${n} versões`}</h3>
          <Versions items={data.missing} label="Versões que faltam" />
          {(e.status === "running" || e.status === "stopped") &&
            <div><button type="button" className="primary" disabled={off} onClick={onUpdate}>{n === 1 ? "Aplicar a versão" : `Aplicar as ${n}`}</button></div>}
        </section>
      )}
      <section>
        <h3>{data.applied.length ? `Já no container (${data.applied.length})` : "Já no container"}</h3>
        {data.applied.length ? <Versions items={[...data.applied].reverse()} label="Versões no container" /> : <p className="muted">Nenhuma versão ainda.</p>}
        <Baseline scope={e.scope} at={data.baseline_at} />
      </section>
      {e.status !== "failed" && <Changes e={e} changes={data.changes} off={off} onCheck={onCheck} />}
      <div><button type="button" disabled={off} onClick={onRecreate}>Recriar do zero</button></div>
    </div>
  );
}

/** O que foi mudado na mão: compara quando a pessoa pede, e o resultado fica até a versão do container mudar. */
function Changes({ e, changes, off, onCheck }: { e: LocalEnv; changes: LocalContents["changes"]; off: boolean; onCheck: () => void }) {
  const navigate = useNavigate();
  const { me } = useSession();
  function ask() {
    if (!changes) return;
    const more = changes.objects.length - 3;
    const prefill: Prefill = { title: `Muda ${changes.objects.slice(0, 3).join(", ")}${more > 0 ? ` e mais ${more}` : ""}`,
      scope: e.scope, sql: changes.sql, rollback_sql: changes.rollback_sql };
    navigate("/requests/new", { state: { prefill } });
  }
  return (
    <section>
      <div className="row spread">
        <h3>Mudou na mão, fora de versão</h3>
        <button type="button" disabled={off || e.status !== "running"} onClick={onCheck}>
          {e.status === "checking" ? "Comparando…" : changes ? "Comparar de novo" : "Procurar mudanças"}
        </button>
      </div>
      {!changes ? <p className="muted">Compara o banco com a v0 mais as versões dele. {e.status === "stopped" ? "Inicie o container para comparar." : "A primeira vez demora mais."}</p>
        : !changes.objects.length ? <p className="muted">Nada fora de versão. Comparado {timeAgo(changes.checked_at)}.</p>
        : (
          <>
            {changes.sql && <SqlBlock sql={changes.sql} />}
            {!!changes.unsupported.length && <p className="alert warn">O hub não sabe gerar o SQL de: {changes.unsupported.join(", ")}. Complete na requisição.</p>}
            <div className="row">
              {me?.can_create && <button type="button" className="outline" onClick={ask}>Virar requisição</button>}
              <span className="muted small">Comparado {timeAgo(changes.checked_at)}.</span>
            </div>
          </>
        )}
    </section>
  );
}

function CreateBar({ options, disabled, onCreate }: {
  options: LocalOption[]; disabled: boolean; onCreate: (scope: string, mirrors: LocalMirrors) => Promise<void>;
}) {
  const [scope, setScope] = useState("");
  const [mirrors, setMirrors] = useState<LocalMirrors>("latest");
  const [busy, setBusy] = useState(false);
  const option = options.find((o) => o.scope === scope) ?? options[0];
  const version = option?.versions.find((v) => v.mirrors === mirrors) ?? option?.versions[0];
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!option || !version) return;
    setBusy(true);
    await onCreate(option.scope, version.mirrors);
    setBusy(false);
  }
  return (
    <form className="panel le-create" aria-label="Novo container" onSubmit={(e) => void submit(e)}>
      <label>Escopo
        <select value={option?.scope ?? ""} disabled={disabled || !option} onChange={(e) => setScope(e.target.value)}>
          {options.map((o) => <option key={o.scope}>{o.scope}</option>)}
        </select>
      </label>
      <label>Versão
        <select value={version?.mirrors ?? ""} disabled={disabled || !option} onChange={(e) => setMirrors(e.target.value as LocalMirrors)}>
          {option?.versions.map((v) => <option key={v.mirrors} value={v.mirrors}>{mirrorLabel(v.mirrors)} ({v.version})</option>)}
        </select>
      </label>
      <button type="submit" className="primary" disabled={disabled || busy || !option}><Icon name="plus" size={16} />Criar container</button>
      {!disabled && option && version && <Preview scope={option.scope} mirrors={version.mirrors} version={version.version} />}
      {!disabled && !option && <span className="muted small">Nenhum escopo com v0 cadastrada (Gestão → Escopos).</span>}
    </form>
  );
}

const PILL: Record<LocalEnv["status"], [string, string]> = {
  creating: ["criando", "run"], updating: ["atualizando", "run"], recreating: ["recriando", "run"], checking: ["comparando", "run"], starting: ["iniciando", "run"], stopping: ["parando", "run"], removing: ["apagando", "run"],
  failed: ["falhou", "bad"], running: ["rodando", "ok"], stopped: ["parado", ""], missing: ["sumiu do Docker", "warn"],
};

function Row({ e, connected, ask }: { e: LocalEnv; connected: boolean; ask: (call: () => Promise<unknown>) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [log, setLog] = useState<string | null>(null);
  const off = !connected || busy;
  const run = async (call: () => Promise<unknown>) => { setBusy(true); await ask(call); setBusy(false); };
  const [text, tone] = PILL[e.status];
  const act = (action: LocalAction) => () => void run(() => api.actLocalEnv(e.id, action));
  const remove = () => {
    if (window.confirm(`Apagar ${e.name}? Os dados dele vão junto, e não tem volta.`)) void run(() => api.removeLocalEnv(e.id));
  };
  const [wl, own] = e.version.split(".");
  return (
    <li className={`le-row ${e.status === "creating" || e.status === "recreating" ? "creating" : ""}`} aria-label={e.name}>
      <div className="le-main">
        <div className="le-name">
          <button type="button" className="linklike le-open" aria-expanded={open} onClick={() => setOpen(!open)}><Icon name="right" size={14} />{e.name}</button>
          {e.port && <span className="small muted"><span className="mono">127.0.0.1:{e.port}</span> <Copy text={envUrl(e)} label="copiar URL" className="linklike" /> · <Copy text={envJdbc(e)} label="copiar JDBC" className="linklike" /></span>}
        </div>
        <span>{mirrorLabel(e.mirrors)}</span>
        <div className="le-version">
          <span className="mono">{wl}<span>.{own}</span></span>
          {["creating", "recreating", "updating"].includes(e.status) ? <span className="muted small">rumo a {e.target_version}</span>
            : e.status === "failed" ? <span className="bad-text small">{e.version === e.target_version ? "não terminou" : `parou antes de ${e.target_version}`}</span>
            : e.behind ? <span className="warn-text small">faltam {e.behind}</span>
            : <span className="muted small">em dia</span>}
        </div>
        <div><span className={`badge ${connected ? tone : ""}`}>{connected ? text : e.status === "missing" ? text : `estava ${text}`}</span></div>
        <div className="le-actions">
          {e.status === "creating" && <button type="button" disabled={off} onClick={() => void run(() => api.removeLocalEnv(e.id))}>Cancelar</button>}
          {e.status === "failed" && <button type="button" className="outline" disabled={off} onClick={act("retry")}>Tentar de novo</button>}
          {!!e.behind && (e.status === "running" || e.status === "stopped") && <button type="button" className="outline" disabled={off} onClick={act("update")}>Atualizar</button>}
          {(["running", "stopping", "checking"].includes(e.status)) && <button type="button" disabled={off || isBusy(e)} onClick={act("stop")}>Parar</button>}
          {(e.status === "stopped" || e.status === "starting") && <button type="button" disabled={off || isBusy(e)} onClick={act("start")}>Iniciar</button>}
          {e.status !== "creating" && <button type="button" className="danger" disabled={off || isBusy(e)} onClick={remove}>Apagar</button>}
        </div>
      </div>
      {!!e.steps.length && <Steps e={e} />}
      {e.error && (
        <div className="le-error">
          <div className="code-box"><pre className="code">{e.error}</pre><CopyButton text={e.error} label="Copiar o erro" /></div>
          <div className="row spread">
            <span className="muted">{!e.steps.length || !e.port ? "" : `O banco ficou de pé em ${e.version}, dá para conectar e olhar. ${e.status === "failed" ? "Tentar de novo" : "Atualizar"} continua de onde parou. Se o que você fez na mão conflita com a versão, use Recriar do zero.`}</span>
            {e.has_log && <button type="button" onClick={() => {
              if (log !== null) { setLog(null); return; }
              api.localEnvLog(e.id).then((r) => setLog(r.log)).catch((x) => setLog((x as Error).message));
            }}>{log === null ? "Ver o log inteiro" : "Fechar o log"}</button>}
          </div>
          {log !== null && <pre className="code le-log">{log}</pre>}
        </div>
      )}
      {e.note && <p className="alert ok">{e.note}</p>}
      {open && <Detail e={e} off={off || isBusy(e)} onUpdate={act("update")} onCheck={act("check")} onRecreate={() => {
        if (window.confirm(`Recriar ${e.name} do zero? Os dados e o que você mudou na mão se perdem. Ele volta com a v0 e as versões de agora, na mesma porta se ela estiver livre.`)) act("recreate")();
      }} />}
    </li>
  );
}

const MARK = { passed: "check", failed: "cross" } as const;

function Steps({ e }: { e: LocalEnv }) {
  const names = { postgres: "Subir o Postgres", v0: `Carregar a v0 do ${e.scope}`,
    versions: `Aplicar as versões até ${e.target_version}`, verify: "Conferir as versões" };
  const said = { pending: "a fazer", running: "em andamento", passed: "feito", failed: "falhou" };
  return (
    <ol className="le-steps" aria-label="Passos">
      {e.steps.map((s) => (
        <li key={s.name} className={s.status}>
          <span className="le-mark" role="img" aria-label={said[s.status]}>
            {(s.status === "passed" || s.status === "failed") && <Icon name={MARK[s.status]} size={18} />}
          </span>
          <span>{names[s.name]}</span>
          <span className="small muted">{s.detail}</span>
        </li>
      ))}
    </ol>
  );
}
