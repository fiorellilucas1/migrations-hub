import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { Icon } from "../components/Icon";
import { OpenReleases } from "../components/OpenReleases";
import { Pager, ShowMore, useShowMore } from "../components/Pager";
import { SkeletonRows } from "../components/Skeleton";
import { groupName } from "../release";
import { banksOf, envsOf, pickEnv, STATE, versionGroups, type Bank, type VersionGroup } from "../rollout";
import { covers } from "../scope";
import type { ReleaseList, VersionMatrix } from "../types";

const PER_PAGE = 10;

/**
 * Versões em duas abas. "Fechadas": as que ainda estão chegando no ambiente escolhido em cima, e as que já estão em
 * todos os bancos dele embaixo; com um cliente escolhido, o que falta e o que já foi aplicado no banco dele. Cada uma
 * abre a página dela. "Em preparo": as demandas com requisição aprovada ou em andamento, para fechar a versão.
 * Aba, cliente, ambiente e busca ficam na URL.
 */
export function Versions() {
  const [params, setParams] = useSearchParams();
  const [matrix, setMatrix] = useState<VersionMatrix | null>(null);
  const [releases, setReleases] = useState<ReleaseList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loadReleases = useCallback(() => api.listReleases().then(setReleases).catch((e) => setError(e.message)), []);
  const loadMatrix = useCallback(() => api.versionMatrix().then(setMatrix).catch((e) => setError(e.message)), []);
  useEffect(() => { loadReleases(); loadMatrix(); }, [loadReleases, loadMatrix]);

  const preparing = params.get("tab") === "preparo";
  const set = (changes: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(changes)) if (v) next.set(k, v); else next.delete(k);
    setParams(next, { replace: true });
  };
  const openCount = releases ? releases.items.filter((r) => r.status !== "closed").length + releases.upcoming.length : 0;

  return (
    <>
      <div className="page-head"><h1>Versões</h1></div>
      <div className="page-tabs" role="tablist" aria-label="Versões">
        <button type="button" role="tab" aria-selected={!preparing} onClick={() => set({ tab: "" })}>Fechadas</button>
        <button type="button" role="tab" aria-selected={preparing} onClick={() => set({ tab: "preparo" })}>
          Em preparo{openCount > 0 && <span className="muted">{openCount}</span>}
        </button>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      {preparing
        ? releases ? <OpenReleases data={releases} reload={loadReleases} onClosed={loadMatrix} /> : !error && <Loading />
        : matrix ? <Closed matrix={matrix} releases={releases} params={params} set={set} /> : !error && <Loading />}
    </>
  );
}

const Loading = () => <section className="panel list"><SkeletonRows rows={6} /></section>;

type Row = { g: VersionGroup; title: string; banks: Bank[] };

function Closed({ matrix, releases, params, set }: {
  matrix: VersionMatrix; releases: ReleaseList | null; params: URLSearchParams; set: (c: Record<string, string>) => void;
}) {
  const [page, setPage] = useState(1);
  const clients = [...new Set(matrix.targets.map((t) => t.client))];
  const client = clients.includes(params.get("client") ?? "") ? params.get("client")! : "";
  const targets = client ? matrix.targets.filter((t) => t.client === client) : matrix.targets;
  const envs = envsOf(targets);
  const env = pickEnv(params.get("env"), envs);
  const search = params.get("q") ?? "";
  const change = (c: Record<string, string>) => { setPage(1); set(c); };

  const groups = useMemo(() => versionGroups(matrix), [matrix]);
  const titles = useMemo(() => new Map(releases?.items.map((r) => [r.id, r.jira_summary])), [releases]);
  const here = targets.filter((t) => t.environment === env);
  const q = search.trim().toLowerCase();
  const rows: Row[] = groups
    .filter((g) => !client || covers(g.items[0].scope, client))
    .map((g) => ({ g, title: (g.releaseId != null && titles.get(g.releaseId)) || g.items[0].title, banks: banksOf(g, here) }))
    .filter(({ g, title }) => !q || [groupName(g), g.jira ?? "", title, ...g.items.flatMap((r) => [`#${r.request_id}`, r.title])]
      .some((s) => s.toLowerCase().includes(q)));
  const arrived = (r: Row) => r.banks.every((b) => b.state === "applied");
  const coming = rows.filter((r) => !arrived(r));
  const done = rows.filter(arrived);
  const list = useShowMore(coming, PER_PAGE);
  const at = Math.min(page, Math.max(1, Math.ceil(done.length / PER_PAGE)));
  const where = client ? `${client}/${env}` : env;

  if (!groups.length) return <section className="panel"><p className="muted" style={{ margin: 0 }}>Nenhuma versão fechada ainda.</p></section>;
  return (
    <>
      <div className="v-filters">
        {clients.length > 0 && <>
          <label>Cliente
            <select value={client} onChange={(e) => change({ client: e.target.value })}>
              <option value="">Todos os clientes</option>
              {clients.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          </label>
          <label>Ambiente
            <select value={env} onChange={(e) => change({ env: e.target.value })}>
              {envs.map((e) => <option key={e} value={e}>{e}</option>)}
            </select>
          </label>
        </>}
        <label className="v-search">Buscar
          <input type="search" placeholder="1.6, DB-284, #442" value={search} onChange={(e) => change({ q: e.target.value })} />
        </label>
      </div>
      <section className="panel v-panel" aria-label="Versões fechadas">
        {!rows.length ? <p className="muted" style={{ margin: 0 }}>Nada encontrado.</p> : <>
          {coming.length > 0 && <>
            <h2>{client ? `Falta aplicar em ${where}` : `Ainda chegando em ${where}`}</h2>
            <ul className="v-list" aria-label="Ainda chegando">
              {list.shown.map((r) => <VersionRow key={r.g.key} row={r} env={env} client={client} coming />)}
            </ul>
            <ShowMore hidden={list.hidden} step={PER_PAGE} what="versões" onClick={list.more} />
          </>}
          {done.length > 0 && <>
            {here.length > 0 && <div className="tl-current"><span>{client ? `Já aplicadas em ${where}` : `Já em todos os bancos de ${where}`}</span></div>}
            <ul className="v-list" aria-label="Já aplicadas">
              {done.slice((at - 1) * PER_PAGE, at * PER_PAGE).map((r) => <VersionRow key={r.g.key} row={r} env={env} client={client} />)}
            </ul>
          </>}
        </>}
        {done.length > PER_PAGE && <Pager page={at} perPage={PER_PAGE} total={done.length} onPage={setPage} />}
      </section>
    </>
  );
}

function VersionRow({ row: { g, title, banks }, env, client, coming = false }: { row: Row; env: string; client: string; coming?: boolean }) {
  const { search } = useLocation();
  const scope = g.items[0].scope;
  const applied = banks.filter((b) => b.state === "applied").length;
  const failed = banks.filter((b) => b.state === "failed").length;
  const one = banks.length === 1 ? STATE[banks[0].state] : null;
  const tone = one ? one.cls : failed ? "bad" : "warn";
  // Merge de antes das versões por demanda: não tem página de versão, só a requisição.
  const to = g.label ? `/versions/${g.label}?env=${env}` : `/requests/${g.items[0].request_id}`;
  return (
    <li>
      <Link className={`v-row ${coming ? "coming" : ""}`} to={to} state={{ from: search }}>
        <strong className="mono">{groupName(g)}</strong>
        <span className="v-main">
          <span className="v-title">{title} <span className="muted small">{g.jira}{!client && scope !== "whitelabel" && <> · só {scope}</>}</span></span>
          {coming ? (
            <span className={`v-progress ${tone}`}>
              <span>{one ? one.label : `${applied} de ${banks.length} bancos`}{!one && failed > 0 && `, ${failed} com falha`}</span>
              {!one && <span className="v-bar" aria-hidden="true"><span style={{ width: `${(100 * applied) / banks.length}%` }} /></span>}
            </span>
          ) : !banks.length && env && <span className="muted small">nenhum banco em {env}</span>}
        </span>
        <Icon name="right" size={16} />
      </Link>
    </li>
  );
}
