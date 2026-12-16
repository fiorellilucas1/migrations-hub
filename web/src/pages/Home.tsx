import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { fmtTime } from "../components/CheckRunView";
import { Icon, type IconName } from "../components/Icon";
import { SkeletonRows } from "../components/Skeleton";
import { StatusBadge } from "../components/StatusBadge";
import { useSession } from "../session";
import { timeAgo } from "../time";
import type { Overview, TargetDatabase } from "../types";

const POLL_MS = 30_000;
const ENVS = ["dev", "stg", "prod"] as const;
type Waiting = Overview["waiting"][number];
type Event = Overview["events"][number];

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const list = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} e ${xs[xs.length - 1]}`);

/**
 * Home: a faixa com quanto há em cada etapa (da requisição ao banco), o que espera por quem abriu, as requisições dele,
 * o que aconteceu há pouco e os bancos. Relê sozinha com a aba à vista.
 */
export function Home() {
  const { me } = useSession();
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () => api.overview().then((d) => { if (alive) { setData(d); setError(null); } }).catch((e) => { if (alive) setError((e as Error).message); });
    load();
    const t = setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
    return () => { alive = false; clearInterval(t); };
  }, []);
  const n = data?.waiting_total ?? 0;

  return (
    <>
      <div className="page-title">
        <div>
          <h1>Início</h1>
          {data && <p>{n ? plural(n, "coisa esperando você", "coisas esperando você") : "Nada esperando você"}</p>}
        </div>
        {me?.can_create && <Link className="button primary" to="/requests/new"><Icon name="plus" size={16} />Nova requisição</Link>}
      </div>
      {error && <div className="alert bad">Não deu para {data ? "atualizar" : "carregar"} o resumo: {error}</div>}
      {!data && !error && <section className="panel list"><SkeletonRows rows={7} /></section>}
      {data && (
        <>
          <Stages s={data.stages} dba={me?.role === "dba"} />
          <div className="home-grid">
            <div className="home-col">
              <Waits items={data.waiting} total={data.waiting_total} />
            </div>
            <div className="home-col">
              <Mine items={data.mine} />
              <Events items={data.events} />
            </div>
          </div>
          <Targets items={data.targets} />
        </>
      )}
    </>
  );
}

function Stages({ s, dba }: { s: Overview["stages"]; dba: boolean }) {
  const items = [
    { to: "/requests?status=checking", label: "Em checks", n: s.in_checks, note: s.in_checks ? "andando agora" : "nada rodando", live: s.in_checks > 0 },
    { to: dba ? "/review" : "/requests?status=awaiting_dba", label: "Esperando o DBA", n: s.awaiting_dba, hot: s.awaiting_dba > 0,
      note: s.oldest_awaiting_dba ? `a mais antiga ${timeAgo(s.oldest_awaiting_dba)}` : "fila vazia" },
    // Só aprovadas antes de a aprovação já pôr na versão: sem nenhuma, a etapa não existe.
    ...(s.approved ? [{ to: "/requests?status=approved", label: "Aprovadas", n: s.approved, note: "falta pôr na versão" }] : []),
    { to: "/versions?tab=preparo", label: "Na versão aberta", n: s.open_requests, note: s.open_releases ? plural(s.open_releases, "versão para fechar", "versões para fechar") : "nenhuma aberta" },
    { to: "/databases", label: "Esperando deploy", n: s.pending_deploys, hot: s.pending_deploys > 0,
      note: s.pending_targets ? `em ${plural(s.pending_targets, "banco", "bancos")}` : "bancos em dia" },
  ];
  return (
    <nav className="panel stages" aria-label="Da requisição ao banco">
      {items.map((i) => (
        <Link key={i.label} to={i.to} className={i.hot ? "hot" : i.n ? undefined : "zero"}>
          <span className="stage-label">{i.label}{i.live && <span className="live-dot" aria-hidden="true" />}</span>
          <strong key={i.n}>{i.n}</strong>
          <span className="muted small">{i.note}</span>
        </Link>
      ))}
    </nav>
  );
}

function describe(w: Waiting): { icon: IconName; tone: string; title: string; note: string; to: string; action: string } {
  const ago = timeAgo(w.since);
  switch (w.kind) {
    case "fix_request": return { icon: "cross", tone: "bad", title: w.title, note: `#${w.request_id}, reprovada ${ago}`, to: `/requests/${w.request_id}`, action: "Corrigir" };
    case "review": return { icon: "queue", tone: "warn", title: w.title, to: `/requests/${w.request_id}`, action: "Revisar",
      note: `#${w.request_id}, ${w.who}, ${ago}${w.irreversible ? ". Operação irreversível" : ""}` };
    case "drift_fix": return { icon: "alert", tone: "warn", title: `Correção de drift em ${w.title}`, note: `o hub já montou o SQL, ${ago}`, to: `/databases/${w.target_database_id}#drift`, action: "Revisar" };
    case "merge": return { icon: "versions", tone: "", title: w.title, note: `#${w.request_id}, aprovada, falta pôr na versão`, to: `/requests/${w.request_id}`, action: "Pôr na versão" };
    case "close_release": return { icon: "versions", tone: "", title: `Fechar a versão da demanda ${w.jira_key}`, to: "/versions?tab=preparo", action: "Ver versão",
      note: plural(w.count ?? 0, "requisição aprovada", "requisições aprovadas") };
    case "deploy": return { icon: "deploy", tone: "", title: `Deploy em ${w.title}`, to: `/databases/${w.target_database_id}`, action: "Ver banco",
      note: `${w.versions.length > 4 ? `${w.versions.length} versões` : `${w.versions.length === 1 ? "versão" : "versões"} ${list(w.versions)}`} já pode${w.versions.length === 1 ? "" : "m"} ir` };
  }
}

function Waits({ items, total }: { items: Waiting[]; total: number }) {
  return (
    <section className="panel card" aria-label="Esperando você">
      <header><h2>Esperando você</h2></header>
      {!items.length && <p className="muted card-empty">Tudo em dia. O que precisar de você aparece aqui.</p>}
      <ul>
        {items.map((w, i) => {
          const d = describe(w);
          return (
            <li key={`${w.kind}-${w.request_id ?? w.target_database_id ?? w.jira_key}`} className="card-item enter" style={{ animationDelay: `${i * 30}ms` }}>
              <span className={`card-icon ${d.tone}`}><Icon name={d.icon} /></span>
              <div><strong>{d.title}</strong><span className="muted small">{d.note}</span></div>
              <Link className="button" to={d.to} aria-label={`${d.action}: ${d.title}`}>{d.action}</Link>
            </li>
          );
        })}
      </ul>
      {total > items.length && <p className="muted small card-more">E mais {total - items.length}.</p>}
    </section>
  );
}

function Mine({ items }: { items: Overview["mine"] }) {
  if (!items.length) return null;
  return (
    <section className="panel card" aria-label="Suas requisições">
      <header><h2>Suas requisições</h2><Link to="/requests?mine=1">Ver todas</Link></header>
      <ul>
        {items.map((r) => (
          <li key={r.id} className="card-item">
            <div><Link className="row-title" to={`/requests/${r.id}`}>{r.title}</Link>
              <span className="muted small">#{r.id}{r.release_label ? `, versão ${r.release_label}` : `, ${timeAgo(r.updated_at)}`}</span></div>
            {r.missing_targets === null ? <StatusBadge status={r.status} retesting={r.retesting} />
              : r.missing_targets ? <span className="muted small">falta em {plural(r.missing_targets, "banco", "bancos")}</span>
              : <span className="ok-text small">em todos os bancos</span>}
          </li>
        ))}
      </ul>
    </section>
  );
}

const EVENT: Record<Event["kind"], { icon: IconName; tone: string; text: (e: Event) => string }> = {
  deployed: { icon: "deploy", tone: "ok", text: (e) => `aplicada por ${e.who}` },
  deploy_failed: { icon: "cross", tone: "bad", text: (e) => `o deploy de ${e.who} falhou` },
  rolled_back: { icon: "alert", tone: "warn", text: (e) => `desfeita por ${e.who}` },
  release_closed: { icon: "versions", tone: "", text: (e) => (e.who ? `fechada por ${e.who}` : "fechada") },
  approved: { icon: "check", tone: "ok", text: (e) => `aprovada por ${e.who}` },
  rejected: { icon: "cross", tone: "bad", text: (e) => (e.who ? `reprovada por ${e.who}` : "reprovada pelo check") },
};

function Events({ items }: { items: Event[] }) {
  return (
    <section className="panel card" aria-label="O que aconteceu">
      <header><h2>O que aconteceu</h2></header>
      {!items.length && <p className="muted card-empty">Nada ainda.</p>}
      <ul>
        {items.map((e) => {
          const k = EVENT[e.kind];
          const to = e.request_id ? `/requests/${e.request_id}` : e.target_database_id ? `/databases/${e.target_database_id}` : "/versions";
          return (
            <li key={`${e.kind}-${e.at}-${e.title}`} className="card-item">
              <span className={`card-icon ${k.tone}`}><Icon name={k.icon} /></span>
              <div><Link className="row-title" to={to}>{e.title}</Link><span className="muted small">{k.text(e)}</span></div>
              <time className="muted small nowrap" dateTime={e.at} title={fmtTime(e.at)}>{timeAgo(e.at)}</time>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function state(t: TargetDatabase): { tone: string; text: string } {
  if (t.drift_color === "red" || t.drift_color === "yellow") return { tone: t.drift_color === "red" ? "bad-text" : "warn-text", text: "com drift" };
  if (t.pending_count) return { tone: "warn-text", text: plural(t.pending_count, "versão pendente", "versões pendentes") };
  return { tone: "ok-text", text: "em dia" };
}

function Targets({ items }: { items: TargetDatabase[] }) {
  if (!items.length) return null;
  const envs = ENVS.filter((e) => items.some((t) => t.environment === e));
  const clients = [...new Set(items.map((t) => t.client))];
  return (
    <section className="panel list home-targets" aria-label="Bancos">
      <header><h2>Bancos</h2><Link to="/versions">Ver por versão</Link></header>
      <div style={{ overflowX: "auto" }}>
        <table>
          <thead><tr><th scope="col">Cliente</th>{envs.map((e) => <th key={e} scope="col">{e}</th>)}</tr></thead>
          <tbody>
            {clients.map((c) => (
              <tr key={c}>
                <th scope="row">{c}</th>
                {envs.map((e) => (
                  <td key={e}>
                    {items.filter((t) => t.client === c && t.environment === e).map((t) => {
                      const s = state(t);
                      return (
                        <Link key={t.id} className="target-cell" to={`/databases/${t.id}`} aria-label={`${c}/${e}: ${t.current_release ?? "sem versão"}, ${s.text}`}>
                          <span className="mono">{t.current_release ?? (t.current_version != null ? "sem versão" : "nenhuma")}</span>
                          <span className={`small ${s.tone}`}>{s.text}</span>
                        </Link>
                      );
                    })}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
