import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { fmtTime } from "../components/CheckRunView";
import type { Version } from "../types";

/** Versões: as migrations mergeadas, da maior para a menor. */
export function VersionList() {
  const [scope, setScope] = useState("");
  const [items, setItems] = useState<Version[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
    const t = setTimeout(() => api.listVersions({ scope: scope.trim() })
      .then((p) => { setItems(p.items); setNext(p.next_cursor ?? null); })
      .catch((e) => setError(e.message)), scope ? 300 : 0);
    return () => clearTimeout(t);
  }, [scope]);

  const more = () =>
    api.listVersions({ scope: scope.trim(), cursor: next })
      .then((p) => { setItems((cur) => [...cur, ...p.items]); setNext(p.next_cursor ?? null); })
      .catch((e) => setError(e.message));

  return (
    <section className="panel">
      <h1>Versões</h1>
      <div className="row">
        <label className="inline">
          Escopo
          <input aria-label="Filtrar por escopo" placeholder="core ou client:nome" value={scope}
            onChange={(e) => setScope(e.target.value)} />
        </label>
      </div>
      {error && <div className="alert bad">{error}</div>}
      <div style={{ overflowX: "auto" }}>
        <table>
          <thead><tr><th>Versão</th><th>Requisição</th><th>Escopo</th><th>Merge</th><th>Commit de merge</th></tr></thead>
          <tbody>
            {items.map((v) => (
              <tr key={v.version_number}>
                <td className="num"><strong>{v.version_number}</strong></td>
                <td><Link to={`/requests/${v.request_id}`}>#{v.request_id} {v.title}</Link></td>
                <td><code>{v.scope}</code></td>
                <td className="muted small">{fmtTime(v.merged_at)}</td>
                <td><code>{v.merge_commit_sha.slice(0, 10)}</code></td>
              </tr>
            ))}
            {!items.length && !error && <tr><td colSpan={5} className="muted">Nenhuma versão.</td></tr>}
          </tbody>
        </table>
      </div>
      {next && <div><button onClick={more}>Carregar mais</button></div>}
    </section>
  );
}
