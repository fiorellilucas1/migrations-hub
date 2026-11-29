import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { useSession } from "../session";
import type { ReviewQueueItem } from "../types";

/** Fila do DBA: só a lista. A decisão é tomada no detalhe da requisição, onde estão o check e o SQL. */
export function ReviewQueue() {
  const { me } = useSession();
  const [items, setItems] = useState<ReviewQueueItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api.reviewQueue().then((p) => setItems(p.items)).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  if (me && me.role !== "dba") return <div className="alert warn">A fila de revisão é só para DBA. Troque de usuário no topo.</div>;
  if (error) return <div className="alert bad">{error}</div>;
  if (!items) return <p className="muted">Carregando…</p>;

  return (
    <section className="panel">
      <h1>Fila do DBA</h1>
      <p className="muted small">Requisições cujo commit mais recente passou nos checks e ainda não tem decisão. Abra uma para decidir.</p>
      {!items.length ? <p className="muted">Nada para revisar.</p> : (
        <table>
          <thead><tr><th>Requisição</th><th>Quem pediu</th><th>Escopo</th><th>Avisos</th></tr></thead>
          <tbody>
            {items.map(({ request: r, migration: m }) => {
              const warnings = m.warnings ?? [];
              const irreversible = warnings.some((w) => w.rule === "irreversible");
              return (
                <tr key={m.id}>
                  <td><Link to={`/requests/${r.id}`}>#{r.id} {r.title}</Link><br /><code className="muted small">{m.changeset_id}</code></td>
                  <td>{r.requester.github_login}</td>
                  <td><code>{r.scope}</code></td>
                  <td>
                    <div className="row" style={{ gap: 6 }}>
                      {irreversible && <span className="badge warn">irreversível</span>}
                      {warnings.length > 0 && <span className="badge warn">{warnings.length} aviso(s)</span>}
                      {m.check_outdated && <span className="badge warn">check desatualizado</span>}
                      {!warnings.length && !m.check_outdated && <span className="muted">—</span>}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}
