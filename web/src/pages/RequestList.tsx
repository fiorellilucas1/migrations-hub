import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { useSession } from "../session";
import { STATUS_OPTIONS, StatusBadge, statusLabel } from "../components/StatusBadge";
import { fmtTime } from "../components/CheckRunView";
import type { Request } from "../types";

const SEARCH_DELAY_MS = 250;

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
    <section className="panel">
      <div className="row spread">
        <h1>Requisições</h1>
        {me?.can_create && <Link className="button primary" to="/requests/new">Nova requisição</Link>}
      </div>
      <div className="row">
        <input type="search" className="list-search" aria-label="Buscar requisição" placeholder="Buscar: título, #17, DB-290, autor…"
          value={query} onChange={(e) => setQuery(e.target.value)} />
        <label className="inline">
          Status
          <select aria-label="Filtrar por status" value={status} onChange={(e) => setFilter("status", e.target.value)}>
            <option value="">todos</option>
            {STATUS_OPTIONS.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
          </select>
        </label>
        <label className="inline"><input type="checkbox" checked={mine} onChange={(e) => setFilter("mine", e.target.checked ? "1" : "")} /> Só as minhas</label>
      </div>
      {error && <div className="alert bad">{error}</div>}
      <div style={{ overflowX: "auto" }}>
        <table>
          <thead><tr><th>#</th><th>Título</th><th>Status</th><th>Quem pediu</th><th>Escopo</th><th>Atualizada</th></tr></thead>
          <tbody>
            {(items ?? []).map((r) => (
              <tr key={r.id}>
                <td className="num">{r.id}</td>
                <td><Link className="clamp" title={r.title} to={`/requests/${r.id}`}>{r.title}</Link>
                  {r.jira && <> <code className="muted small">{r.jira.key}</code></>}
                  {r.created_via === "mcp" && <> <span className="badge ai" title="Criada por um cliente de IA (MCP)">via IA</span></>}</td>
                <td><StatusBadge status={r.status} /></td>
                <td className="nowrap">{r.requester.github_login}</td>
                <td><code>{r.scope}</code></td>
                <td className="muted small nowrap">{fmtTime(r.updated_at)}</td>
              </tr>
            ))}
            {!items && !error && <tr><td colSpan={6} className="muted">Carregando…</td></tr>}
            {items && !items.length && !error && (
              <tr><td colSpan={6} className="muted">{filtered ? <>Nenhuma requisição com esses filtros.{" "}
                <button type="button" className="linklike" onClick={() => { setQuery(""); setParams({}, { replace: true }); }}>Limpar filtros</button></> : "Nenhuma requisição."}</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {next && <div><button type="button" disabled={loadingMore} onClick={more}>{loadingMore ? "Carregando…" : "Carregar mais"}</button></div>}
    </section>
  );
}
