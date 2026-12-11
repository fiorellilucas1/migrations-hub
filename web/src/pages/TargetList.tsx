import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { DriftBadge } from "../components/DriftPanel";
import type { TargetDatabase } from "../types";

/** Bancos de destino: versão atual e quantas versões faltam em cada um. */
export function TargetList() {
  const [items, setItems] = useState<TargetDatabase[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => { api.listTargets().then((r) => setItems(r.items)).catch((e) => setError(e.message)); }, []);

  return (
    <section className="panel">
      <h1>Bancos de destino</h1>
      {error && <div className="alert bad">{error}</div>}
      {!items && !error && <p className="muted">Carregando…</p>}
      {items && (
        <div style={{ overflowX: "auto" }}>
          <table>
            <thead><tr><th>Banco</th><th>Cliente</th><th>Ambiente</th><th>Versão atual</th><th>Versões pendentes</th><th>Drift</th></tr></thead>
            <tbody>
              {items.map((t) => (
                <tr key={t.id}>
                  <td><Link to={`/databases/${t.id}`}>{t.client}/{t.environment}</Link></td>
                  <td>{t.client}</td>
                  <td><span className={`badge ${t.environment === "prod" ? "warn" : ""}`}>{t.environment}</span></td>
                  <td className="num mono">{t.current_release ?? (t.current_version != null ? "sem versão" : "nenhuma")}</td>
                  <td className="num">{t.pending_count ? <span className="badge run">{t.pending_count}</span> : "0"}</td>
                  <td><Link to={`/databases/${t.id}#drift`}><DriftBadge color={t.drift_color} status={t.drift_status} /></Link></td>
                </tr>
              ))}
              {!items.length && <tr><td colSpan={6} className="muted">Nenhum banco de destino cadastrado.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
