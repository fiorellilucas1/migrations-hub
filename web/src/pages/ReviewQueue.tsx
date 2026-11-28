import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Findings } from "../components/CheckRunView";
import { DecisionForm } from "../components/DecisionForm";
import { useSession } from "../session";
import type { ReviewQueueItem } from "../types";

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
    <>
      <section className="panel"><h1>Fila do DBA</h1>
        <p className="muted small">Requisições cujo commit mais recente passou nos checks e ainda não tem decisão.</p>
        {!items.length && <p className="muted">Nada para revisar.</p>}
      </section>
      {items.map(({ request: r, migration: m }) => (
        <section className="panel" key={m.id}>
          <div className="row spread">
            <h2><Link to={`/requests/${r.id}`}>#{r.id} {r.title}</Link></h2>
            <span className="muted small">{r.requester.github_login} · <code>{r.scope}</code> · <code>{m.changeset_id}</code></span>
          </div>
          {m.check_outdated && <div className="alert warn">Check desatualizado: houve merge depois do último check. Rode "Testar agora" no detalhe antes de decidir.</div>}
          <Findings items={m.warnings ?? []} />
          {m.generated_sql && <pre>{m.generated_sql}</pre>}
          <DecisionForm migrationId={m.id} warnings={m.warnings ?? []} onDone={load} />
        </section>
      ))}
    </>
  );
}
