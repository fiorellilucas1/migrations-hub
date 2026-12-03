import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useSession } from "../session";
import { STATUS_OPTIONS, StatusBadge, statusLabel } from "../components/StatusBadge";
import { fmtTime } from "../components/CheckRunView";
import type { Request } from "../types";

export function RequestList() {
  const { me } = useSession();
  const [status, setStatus] = useState("");
  const [mine, setMine] = useState(false);
  const [items, setItems] = useState<Request[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    api.listRequests({ status, mine })
      .then((p) => { setItems(p.items); setNext(p.next_cursor ?? null); })
      .catch((e) => setError(e.message));
  }, [status, mine]);

  const more = () =>
    api.listRequests({ status, mine, cursor: next })
      .then((p) => { setItems((cur) => [...cur, ...p.items]); setNext(p.next_cursor ?? null); })
      .catch((e) => setError(e.message));

  return (
    <section className="panel">
      <div className="row spread">
        <h1>Requisições</h1>
        {me?.can_create && <Link className="button primary" to="/requests/new">Nova requisição</Link>}
      </div>
      <div className="row">
        <label className="inline">
          Status
          <select aria-label="Filtrar por status" value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">todos</option>
            {STATUS_OPTIONS.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
          </select>
        </label>
        <label className="inline"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Só as minhas</label>
      </div>
      {error && <div className="alert bad">{error}</div>}
      <div style={{ overflowX: "auto" }}>
        <table>
          <thead><tr><th>#</th><th>Título</th><th>Status</th><th>Quem pediu</th><th>Escopo</th><th>Atualizada</th></tr></thead>
          <tbody>
            {items.map((r) => (
              <tr key={r.id}>
                <td className="num">{r.id}</td>
                <td><Link to={`/requests/${r.id}`}>{r.title}</Link>
                  {r.created_via === "mcp" && <> <span className="badge ai" title="Criada por um cliente de IA (MCP)">via IA</span></>}</td>
                <td><StatusBadge status={r.status} /></td>
                <td>{r.requester.github_login}</td>
                <td><code>{r.scope}</code></td>
                <td className="muted small">{fmtTime(r.updated_at)}</td>
              </tr>
            ))}
            {!items.length && !error && <tr><td colSpan={6} className="muted">Nenhuma requisição.</td></tr>}
          </tbody>
        </table>
      </div>
      {next && <div><button onClick={more}>Carregar mais</button></div>}
    </section>
  );
}
