import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useSession } from "../session";
import { STATUS_OPTIONS, StatusBadge, statusLabel } from "../components/StatusBadge";
import { fmtTime } from "../components/CheckRunView";
import { Icon } from "../components/Icon";
import { Person } from "../components/Person";
import { SkeletonRows } from "../components/Skeleton";
import { timeAgo } from "../time";
import type { Request } from "../types";

const SEARCH_DELAY_MS = 250;
const CHIPS = [
  { status: "", label: "Todas" }, { status: "awaiting_dba", label: "Aguardando DBA" }, { status: "approved", label: "Aprovadas" },
  { status: "merged", label: "Mergeadas" }, { status: "rejected", label: "Reprovadas" },
];

export function RequestList() {
  const { me } = useSession();
  // Os filtros ficam no endereço: voltar de uma requisição (ou mandar o link) mantém a lista como estava.
  const [params, setParams] = useSearchParams();
  const raw = params.get("status") ?? "";
  const status = STATUS_OPTIONS.includes(raw) ? raw : "";
  const mine = params.get("mine") === "1";
  const q = params.get("q") ?? "";
  const [query, setQuery] = useState(q);
  const [items, setItems] = useState<Request[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const filter = `${status}|${mine}|${q}`;
  const current = useRef(filter);
  current.current = filter;

  const setFilter = (key: string, value: string) => setParams((p) => {
    if (value) p.set(key, value); else p.delete(key);
    return p;
  }, { replace: true });

  useEffect(() => { setQuery((cur) => (cur.trim() === q ? cur : q)); }, [q]);
  useEffect(() => {
    const v = query.trim();
    if (v === q) return;
    const t = setTimeout(() => setFilter("q", v), SEARCH_DELAY_MS);
    return () => clearTimeout(t);
  }, [query, params]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let alive = true;  // trocou o filtro antes da resposta: a antiga não cobre a nova
    setError(null);
    api.listRequests({ status, mine, q })
      .then((p) => { if (alive) { setItems(p.items); setNext(p.next_cursor ?? null); } })
      .catch((e) => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [status, mine, q]);

  // Os números dos atalhos: de todas ou só das minhas, como a lista. Sem eles a tela funciona igual.
  const [counts, setCounts] = useState<Record<string, number> | null>(null);
  useEffect(() => {
    let alive = true;
    api.requestCounts(mine).then((r) => { if (alive) setCounts(r.counts); }).catch(() => { if (alive) setCounts(null); });
    return () => { alive = false; };
  }, [mine]);

  const more = () => {
    const asked = filter;
    setLoadingMore(true);
    api.listRequests({ status, mine, q, cursor: next })
      .then((p) => {
        if (current.current !== asked) return;
        setItems((cur) => [...(cur ?? []), ...p.items]); setNext(p.next_cursor ?? null);
      })
      .catch((e) => { if (current.current === asked) setError(e.message); })
      .finally(() => setLoadingMore(false));
  };
  const filtered = !!(status || mine || q);

  return (
    <>
      <div className="page-title">
        <div>
          <h1>Requisições</h1>
          {counts && <p>{counts.awaiting_dba ? `${counts.awaiting_dba} esperando o DBA` : "Ninguém esperando o DBA"}</p>}
        </div>
        {me?.can_create && <Link className="button primary" to="/requests/new"><Icon name="plus" size={16} />Nova requisição</Link>}
      </div>
      {error && <div className="alert bad">{error}</div>}
      <section className="panel list">
        <div className="list-bar">
          <div className="filter-chips" role="group" aria-label="Atalhos de status">
            {CHIPS.map((c) => (
              <button key={c.status} type="button" aria-pressed={status === c.status} onClick={() => setFilter("status", c.status)}>
                {c.label}{counts && <span className="chip-count"> {c.status ? counts[c.status] ?? 0 : Object.values(counts).reduce((a, b) => a + b, 0)}</span>}
              </button>
            ))}
          </div>
          <label className="inline">
            <span className="sr-only">Status</span>
            <select aria-label="Filtrar por status" value={status} onChange={(e) => setFilter("status", e.target.value)}>
              <option value="">todos os status</option>
              {STATUS_OPTIONS.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
            </select>
          </label>
          <label className="inline"><input type="checkbox" checked={mine} onChange={(e) => setFilter("mine", e.target.checked ? "1" : "")} /> Só as minhas</label>
          <input type="search" className="list-search" aria-label="Buscar requisição" placeholder="Buscar: título, #17, DB-290, autor…"
            value={query} onChange={(e) => setQuery(e.target.value)} />
        </div>
        {!items && !error && <SkeletonRows />}
        {items && !!items.length && (
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead><tr><th>Requisição</th><th>Status</th><th>Quem pediu</th><th>Escopo</th><th>Atualizada</th></tr></thead>
              <tbody>
                {items.map((r, i) => (
                  <tr key={r.id} className="enter" style={{ animationDelay: `${Math.min(i, 8) * 30}ms` }}>
                    <td>
                      <Link className="clamp row-title" title={r.title} to={`/requests/${r.id}`}>{r.title}</Link>
                      <span className="muted small">#{r.id}{r.jira && <> · <code>{r.jira.key}</code></>}</span>
                      {r.created_via === "mcp" && <> <span className="badge ai" title="Criada por um cliente de IA (MCP)">via IA</span></>}
                    </td>
                    <td><StatusBadge status={r.status} retesting={r.retesting} /></td>
                    <td><Person login={r.requester.github_login} /></td>
                    <td><code className="badge">{r.scope}</code></td>
                    <td className="muted nowrap" title={fmtTime(r.updated_at)}>{timeAgo(r.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {items && !items.length && !error && (
          <p className="muted list-empty">{filtered ? <>Nenhuma requisição com esses filtros.{" "}
            <button type="button" className="linklike" onClick={() => { setQuery(""); setParams({}, { replace: true }); }}>Limpar filtros</button></> : "Nenhuma requisição."}</p>
        )}
        {next && <div className="list-foot"><button type="button" disabled={loadingMore} onClick={more}>{loadingMore ? "Carregando…" : "Carregar mais"}</button></div>}
      </section>
    </>
  );
}
