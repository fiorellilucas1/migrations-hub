import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { DriftBadge } from "../components/DriftPanel";
import { SkeletonRows } from "../components/Skeleton";
import type { TargetDatabase } from "../types";

/** Bancos de destino: versão atual e quantas versões faltam em cada um. */
export function TargetList() {
  const [items, setItems] = useState<TargetDatabase[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const behind = (items ?? []).filter((t) => t.pending_count).length;

  useEffect(() => { api.listTargets().then((r) => setItems(r.items)).catch((e) => setError(e.message)); }, []);

  return (
    <>
      <div className="page-title">
        <div><h1>Bancos de destino</h1>{items && <p>{behind ? `${behind} com versão pendente` : "Todos em dia"}</p>}</div>
      </div>
      {error && <div className="alert bad">{error}</div>}
      <section className="panel list">
        {!items && !error && <SkeletonRows rows={4} />}
        {items && !!items.length && (
          <div style={{ overflowX: "auto" }}>
            <table>
              <thead><tr><th>Banco</th><th>Ambiente</th><th>Versão atual</th><th>Versões pendentes</th><th>Drift</th></tr></thead>
              <tbody>
                {items.map((t, i) => (
                  <tr key={t.id} className="enter" style={{ animationDelay: `${Math.min(i, 8) * 30}ms` }}>
                    <td><Link className="row-title" to={`/databases/${t.id}`}>{t.client}/{t.environment}</Link></td>
                    <td><span className={`badge ${t.environment === "prod" ? "env-prod" : ""}`}>{t.environment}</span></td>
                    <td className="num mono">{t.current_release ?? (t.current_version != null ? "sem versão" : "nenhuma")}</td>
                    <td className="num">{t.pending_count ? <span className="badge run">{t.pending_count}</span> : <span className="muted">0</span>}</td>
                    <td><Link to={`/databases/${t.id}#drift`}><DriftBadge color={t.drift_color} status={t.drift_status} /></Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {items && !items.length && <p className="muted list-empty">Nenhum banco de destino cadastrado.</p>}
      </section>
    </>
  );
}
