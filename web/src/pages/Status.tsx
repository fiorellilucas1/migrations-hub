import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Icon } from "../components/Icon";
import { SkeletonRows } from "../components/Skeleton";
import { timeAgo } from "../time";
import { usePageTitle } from "../title";
import type { StatusOverview, StatusProcess } from "../types";

const POLL_MS = 5_000;
const BARS = 30;

type Now = NonNullable<StatusProcess["now"]>;
type Deploy = NonNullable<Now["deploy"]>;
type Instance = StatusProcess["instances"][number];

const NAMES: Record<StatusProcess["service"], string> = { checker: "Checker", publisher: "Publisher", deployer: "Deployer", notifier: "Notifier" };
const ABOUT: Record<StatusProcess["service"], string> = {
  checker: "Testa cada requisição num banco de teste (6 passos) e a versão inteira antes de fechar. Um check por vez em cada instância; com a fila atrasada, sobem mais.",
  publisher: "Gera o arquivo da requisição, faz o commit na branch dela e põe o check na fila. Também grava na main as versões que o checker aprovou.",
  deployer: "Aplica e desfaz versões nos bancos, um deploy por banco por vez, e compara o schema de cada banco com o esperado (drift).",
  notifier: "Manda os alertas no Discord, por DM ou no canal, conforme as regras da Gestão.",
};

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const silent = (p: StatusProcess) => p.state === "down" || p.state === "unknown";

/** "~12 s" ou "~1:50". */
export function duration(s: number | null): string | null {
  if (s == null) return null;
  if (s < 60) return `~${Math.round(s)} s`;
  const m = Math.floor(s / 60);
  return `~${m}:${String(Math.round(s - m * 60)).padStart(2, "0")}`;
}

/** As outras instâncias do processo (a do cartão fica de fora): só existem enquanto a fila está atrasada. */
const others = (p: StatusProcess) => p.instances.filter((i) => i.instance !== p.instance);

function metric(p: StatusProcess): string | null {
  if (p.service === "checker") return p.avg_seconds != null ? `${duration(p.avg_seconds)} por check` : null;
  if (p.service === "deployer") return p.avg_seconds != null ? `${duration(p.avg_seconds)} por requisição` : null;
  if (p.service === "publisher") return p.last_24h != null ? `${p.last_24h} em 24 h` : null;
  return p.last_hour != null ? `${p.last_hour} na última hora` : null;
}

function pill(p: StatusProcess): { label: string; tone: string } {
  if (silent(p)) return { label: "sem sinal", tone: "bad" };
  if (p.state === "working") {
    const n = p.instances.filter((i) => i.state === "working").length;
    return { label: n > 1 ? `${n} trabalhando` : "trabalhando", tone: "run" };
  }
  if (p.state === "disabled") return { label: "desligado", tone: "off" };
  return p.queue_count ? { label: "esperando", tone: "off" } : { label: "em dia", tone: "ok" };
}

function doing(p: StatusProcess): string {
  if (p.state === "unknown") return "Nunca mandou sinal";
  if (p.state === "down") return `Último sinal ${timeAgo(p.seen_at)}`;
  if (p.state === "disabled") return "Sem o token do Discord";
  if (p.state === "working" && p.now) return p.now.title;
  return p.queue_count ? "Parado, com fila" : "Nada para fazer";
}

/**
 * Status (só gestor): os 4 processos do hub em cartões, com a fila e a barra dos últimos trabalhos. Clicar num cartão
 * abre embaixo o que ele está fazendo, a fila dele e os últimos. Relê a cada 5 s com a aba à vista.
 */
export function Status() {
  usePageTitle("Status");
  const [data, setData] = useState<StatusOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [params, setParams] = useSearchParams();
  const open = params.get("p");

  useEffect(() => {
    let alive = true;
    const load = () => api.status().then((d) => { if (alive) { setData(d); setError(null); } })
      .catch((e) => { if (alive) setError((e as Error).message); });
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
    return () => { alive = false; clearInterval(t); };
  }, []);

  const pick = (s: string) => setParams(open === s ? {} : { p: s }, { replace: true });
  const cur = data?.processes.find((p) => p.service === open) ?? null;

  return (
    <>
      <div className="page-title">
        <div>
          <h1>Status</h1>
          <p>O estado do hub agora. Clique num processo para ver o que ele está fazendo e a fila dele.</p>
        </div>
      </div>
      {error && <div className="alert bad">Não deu para {data ? "atualizar" : "carregar"} o status: {error}</div>}
      {!data && !error && <section className="panel list"><SkeletonRows rows={5} /></section>}
      {data && (
        <>
          <Banner processes={data.processes} />
          <div className="st-cards">
            {data.processes.map((p) => <Card key={p.service} p={p} open={open === p.service} onPick={() => pick(p.service)} />)}
          </div>
          {cur && <Details p={cur} onClose={() => setParams({}, { replace: true })} />}
        </>
      )}
    </>
  );
}

function Banner({ processes }: { processes: StatusProcess[] }) {
  const down = processes.filter(silent);
  const queued = processes.reduce((n, p) => n + p.queue_count, 0);
  const filas = queued ? plural(queued, "item nas filas", "itens nas filas") : "filas vazias";
  if (down.length) {
    const names = down.map((p) => NAMES[p.service]).join(", ");
    return (
      <div className="st-banner bad" role="status">
        <span className="st-dot" />
        <strong>{names} sem sinal</strong>
        <span>o que está na fila {down.length === 1 ? "dele" : "deles"} não anda · {filas}</span>
      </div>
    );
  }
  const working = processes.filter((p) => p.state === "working").length;
  const rest = processes.length - working;
  return (
    <div className="st-banner ok" role="status">
      <span className="st-dot" />
      <strong>O hub está funcionando</strong>
      <span>{working ? `${plural(working, "processo trabalhando", "processos trabalhando")}, ${rest} em dia` : `${plural(rest, "processo em dia", "processos em dia")}`} · {filas}</span>
    </div>
  );
}

function Card({ p, open, onPick }: { p: StatusProcess; open: boolean; onPick: () => void }) {
  const { label, tone } = pill(p);
  const bars: string[] = p.history.map((h) => (h.ok ? "ok" : "bad"));
  if (p.state === "working") bars.push("run");
  const shown = bars.slice(-BARS);
  const pad = BARS - shown.length;
  const from = p.history.length ? timeAgo(p.history[Math.max(0, p.history.length - BARS + (p.state === "working" ? 1 : 0))].at) : null;
  const m = metric(p);
  return (
    <button type="button" className={`st-card${open ? " open" : ""}`} aria-pressed={open} onClick={onPick}>
      <div className="st-card-head">
        <div className="st-card-name">
          <strong>{NAMES[p.service]}</strong>
          <span title={doing(p)}>{doing(p)}</span>
        </div>
        <span className={`st-pill ${tone}`}><span className={tone === "run" ? "st-pulse" : ""} />{label}</span>
      </div>
      <div className="st-card-queue">
        <span className="st-big">{p.queue_count}</span>
        <span className="muted">na fila</span>
        {m && <span className="st-metric">{m}</span>}
      </div>
      <div className="st-bars" aria-hidden="true">
        {Array.from({ length: pad }, (_, i) => <span key={`e${i}`} />)}
        {shown.map((b, i) => <span key={i} className={b} />)}
      </div>
      <div className="st-card-foot"><span>{from ?? "nenhum trabalho ainda"}</span><span>agora</span></div>
    </button>
  );
}

function Details({ p, onClose }: { p: StatusProcess; onClose: () => void }) {
  const target = p.now?.kind === "deploy" ? ` · ${p.now.title}` : "";
  const more = p.queue_count - p.queue.length;
  return (
    <section className="st-details" aria-label={`Detalhes do ${NAMES[p.service]}`}>
      <div className="st-details-head">
        <div>
          <strong>{NAMES[p.service]}</strong>
          <span className="muted small">{ABOUT[p.service]}</span>
        </div>
        <button type="button" className="st-close" aria-label="Fechar" onClick={onClose}><Icon name="cross" size={16} /></button>
      </div>
      <div className="st-cols">
        <div className="st-col">
          <section className="st-sec">
            <span className="st-cap">Agora{target}</span>
            <NowView p={p} />
          </section>
          {others(p).length > 0 && (
            <section className="st-sec">
              <span className="st-cap">Outras instâncias · {others(p).length}</span>
              {others(p).map((i) => <InstanceRow key={i.instance} i={i} />)}
            </section>
          )}
          {p.attention.length > 0 && (
            <section className="st-sec">
              <span className="st-cap warn">Precisa de atenção</span>
              {p.attention.map((a) => (
                <div key={a.request_id} className="st-attention">
                  <Link to={`/requests/${a.request_id}`}>{a.title}</Link>
                  <code>{a.error}</code>
                  <span className="muted small">falhou {timeAgo(a.since)} · voltou para o fim da fila</span>
                </div>
              ))}
            </section>
          )}
        </div>
        <section className="st-sec st-list">
          <span className="st-cap">Na fila · {p.queue_count}</span>
          {p.queue.map((q, i) => (
            <div key={i} className="st-row">
              <div>
                {q.request_id ? <Link to={`/requests/${q.request_id}`} className={q.error ? "bad" : ""}>{q.title}</Link>
                  : <span className="st-row-title">{q.title}</span>}
                {q.detail && <span className="muted small">{q.detail}</span>}
                {q.error && <span className="st-error small">{q.error}</span>}
              </div>
              <span className="muted small" title={q.since ?? undefined}>{q.since ? timeAgo(q.since) : "a seguir"}</span>
            </div>
          ))}
          {more > 0 && <span className="muted small st-row">e mais {more}</span>}
          {!p.queue.length && <span className="muted st-row">Nada na fila.</span>}
        </section>
        <div className="st-col">
          {p.recent.length > 0 && (
            <section className="st-sec">
              <span className="st-cap">Últimos</span>
              {p.recent.map((r, i) => (
                <div key={i} className="st-recent">
                  <span className={`st-dot ${r.outcome}`} />
                  {r.request_id ? <Link to={`/requests/${r.request_id}`}>{r.text}</Link> : <span>{r.text}</span>}
                  <span className="muted" title={r.at}>{timeAgo(r.at)}</span>
                </div>
              ))}
            </section>
          )}
          {p.service === "publisher" && (
            <section className="st-sec">
              <span className="st-cap">Resumo</span>
              <div className="st-stats">
                <div><strong>{p.last_24h ?? 0}</strong><span>publicadas em 24 h</span></div>
                <div><strong>{p.attention.length}</strong><span>com erro de Git</span></div>
                <div><strong className="mono">{p.last_release ?? "—"}</strong><span>versão na main</span></div>
              </div>
            </section>
          )}
        </div>
      </div>
    </section>
  );
}

/** Uma instância extra numa linha: o que ela está fazendo e em que passo. */
function InstanceRow({ i }: { i: Instance }) {
  const { now } = i;
  const step = now?.steps.find((s) => s.status === "running");
  const info = [now?.detail, step && `no passo ${step.name}`, now?.deploy && `${now.deploy.done} de ${now.deploy.total}`]
    .filter(Boolean).join(" · ");
  return (
    <div className="st-box" title={i.instance}>
      {!now ? <strong>Parada</strong> : now.request_id ? <Link to={`/requests/${now.request_id}`}>{now.title}</Link> : <strong>{now.title}</strong>}
      <span className="muted small">{now ? info : "Sai sozinha se a fila continuar vazia."}</span>
    </div>
  );
}

function NowView({ p }: { p: StatusProcess }) {
  const now = p.now;
  if (silent(p)) {
    return (
      <div className="st-box">
        <strong>{p.state === "unknown" ? "Nunca mandou sinal" : `Sem sinal ${timeAgo(p.seen_at)}`}</strong>
        <span className="muted small">
          {p.state === "unknown" ? "O processo não subiu, ou é de uma versão do hub de antes da tela Status."
            : `O contêiner ${p.instance ?? ""} parou de responder. ${now ? `O último trabalho foi: ${now.title}.` : ""}`}
        </span>
      </div>
    );
  }
  if (!now || p.state !== "working") {
    return (
      <div className="st-box">
        <strong>{p.state === "disabled" ? "Desligado" : "Parado"}</strong>
        <span className="muted small">
          {p.state === "disabled" ? "Sem HUB_DISCORD_BOT_TOKEN, nenhum alerta vai para o Discord."
            : p.queue_count ? "Tem fila, mas nada pronto para ele agora (por exemplo, o banco do deploy está ocupado)." : "Nada na fila. Ele pega o próximo assim que chegar."}
        </span>
      </div>
    );
  }
  if (now.kind === "check" || now.kind === "release") return <LiveSteps now={now} />;
  if (now.kind === "deploy" && now.deploy) return <DeployProgress d={now.deploy} />;
  if (now.kind === "publish") return <Publish now={now} lastRelease={p.last_release} />;
  return (
    <div className="st-box">
      <strong>{now.title}</strong>
      {now.detail && <span className="muted small">{now.detail}</span>}
      {now.since && <span className="muted small">desde {timeAgo(now.since)}</span>}
    </div>
  );
}

/** O mesmo desenho do check ao vivo da requisição (LiveCheck), com a requisição em cima. */
function LiveSteps({ now }: { now: Now }) {
  const done = now.steps.filter((s) => s.status !== "running" && s.status !== "todo").length;
  return (
    <div className="panel live-check st-live">
      <div className="st-live-head">
        {now.request_id ? <Link to={`/requests/${now.request_id}`}>{now.title}</Link> : <strong>{now.title}</strong>}
        {now.detail && <span className="muted small">{now.detail}</span>}
      </div>
      <div className="row spread">
        <strong>{now.kind === "check" ? "Check rodando" : "Testando a versão"}</strong>
        <span className="muted small" role="status">{done} de {now.steps.length} passos</span>
      </div>
      <div className="track"><div style={{ transform: `scaleX(${now.steps.length ? done / now.steps.length : 0})` }} /></div>
      <ol>
        {now.steps.map((s) => (
          <li key={s.name} className={s.status === "running" ? "now" : s.status === "todo" ? "" : s.status}>
            {s.status === "passed" ? <Icon name="check" size={16} className="drawn" /> : s.status === "failed" ? <Icon name="cross" size={16} className="drawn" />
              : s.status === "running" ? <span className="spinner" aria-hidden="true" /> : <span className="todo" aria-hidden="true" />}
            <span>{s.name}</span>
            <span className="muted small">{s.status === "skipped" ? "pulado" : s.seconds != null ? `${s.seconds.toFixed(1)} s` : ""}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function DeployProgress({ d }: { d: Deploy }) {
  return (
    <div className="st-box st-deploy">
      <div className="st-deploy-head">
        <span className="spinner" aria-hidden="true" />
        <strong>{d.kind === "apply" ? "Aplicando" : "Desfazendo"} a {d.version}</strong>
        <span className="muted small"><strong>{d.done}</strong> de {plural(d.total, "requisição", "requisições")}</span>
      </div>
      <div className="st-segs">
        {d.segments.map((g) => (
          <div key={g.label} style={{ flexGrow: g.total }}>
            <span className="st-seg"><span style={{ width: `${(g.done / g.total) * 100}%` }} /></span>
            <span className={`mono${g.done === g.total ? " muted" : ""}`}>{g.label}</span>
          </div>
        ))}
      </div>
      <span className="muted small">{d.current}</span>
    </div>
  );
}

function Publish({ now, lastRelease }: { now: Now; lastRelease: string | null }) {
  return (
    <div className="st-box st-publish">
      <div className="st-deploy-head">
        <span className="spinner" aria-hidden="true" />
        {now.request_id ? <Link to={`/requests/${now.request_id}`}>{now.title}</Link> : <strong>{now.title}</strong>}
      </div>
      <svg viewBox="0 0 300 70" width="100%" height="70" role="img" aria-label="A branch da requisição saindo da main">
        <line x1="2" y1="18" x2="298" y2="18" className="st-git-main" />
        <circle cx="28" cy="18" r="4" className="st-git-old" />
        <circle cx="76" cy="18" r="4" className="st-git-old" />
        <circle cx="124" cy="18" r="5.5" className="st-git-head" />
        <path d="M124 18 C 150 18, 146 54, 174 54 L 238 54" className="st-git-branch" />
        <circle cx="238" cy="54" r="7" className="st-git-new st-pulse" />
        <text x="2" y="9" className="st-git-label">main</text>
        {lastRelease && <text x="112" y="40" className="st-git-label">{lastRelease}</text>}
        <text x="252" y="58" className="st-git-label accent">#{now.request_id}</text>
      </svg>
      <div className="st-branch">
        <span className="mono" title={now.branch ?? undefined}>{now.branch}</span>
        {now.detail && <span className="muted small">{now.detail}</span>}
      </div>
      <ol className="st-flow">
        {now.steps.map((s) => (
          <li key={s.name} className={s.status}>
            <span className="st-flow-mark">
              {s.status === "passed" ? <Icon name="check" size={10} /> : s.status === "running" ? <span className="st-pulse" /> : null}
            </span>
            <span>{s.name}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}
