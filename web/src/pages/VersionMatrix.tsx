import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { MatrixState, VersionMatrix as Matrix } from "../types";

const STATE: Record<MatrixState, { mark: string; label: string; cls: string }> = {
  applied: { mark: "✓", label: "aplicada", cls: "ok" },
  pending: { mark: "●", label: "pendente", cls: "warn" },
  blocked: { mark: "⏸", label: "espera a ordem", cls: "na" },
  running: { mark: "↻", label: "rodando", cls: "run" },
  failed: { mark: "✗", label: "falhou", cls: "bad" },
  not_applicable: { mark: "—", label: "não se aplica", cls: "na" },
};

/** Matriz de versões: as versões nas linhas, os bancos nas colunas (agrupados por cliente), o estado em cada célula.
 * Cada banco só tem as versões dos escopos que valem para ele (o dele, o do cliente, o whitelabel do ambiente e o
 * whitelabel); o resto é "não se aplica". "Espera a ordem": pendente, mas o ambiente ou a onda anterior ainda não tem
 * a versão (o motivo fica no hover). */
export function VersionMatrix() {
  const [data, setData] = useState<Matrix | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.versionMatrix().then(setData).catch((e) => setError(e.message)); }, []);

  if (error) return <div className="alert bad">{error}</div>;
  if (!data) return <p className="muted">Carregando…</p>;

  const clients = [...new Set(data.targets.map((t) => t.client))];
  const byClient = (c: string) => data.targets.filter((t) => t.client === c);

  return (
    <>
      <div className="page-head">
        <h1>Matriz de versões</h1>
        <div className="row small muted" aria-label="Legenda">
          {(Object.keys(STATE) as MatrixState[]).map((s) => (
            <span key={s} className="row" style={{ gap: 4 }}><span className={`cell-mark ${STATE[s].cls}`} aria-hidden="true">{STATE[s].mark}</span>{STATE[s].label}</span>
          ))}
        </div>
      </div>


      <section className="panel">
        {!data.versions.length ? <p className="muted">Nenhuma versão mergeada ainda.</p> : !data.targets.length ? (
          <p className="muted">Nenhum banco de destino cadastrado.</p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="matrix">
              <thead>
                <tr>
                  <th rowSpan={2}>Versão</th>
                  {clients.map((c) => <th key={c} colSpan={byClient(c).length} className="group">{c}</th>)}
                </tr>
                <tr>
                  {clients.flatMap(byClient).map((t) => (
                    <th key={t.id} className="target">
                      <Link to={`/databases/${t.id}`}>{t.environment}</Link>
                      <span className="muted small"> v{t.current_version ?? "–"} · {t.pending_count} pend.</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.versions.map((v, i) => (
                  <tr key={v.version_number}>
                    <td>
                      <strong className="mono">v{v.version_number}</strong>{" "}
                      <Link to={`/requests/${v.request_id}`}>#{v.request_id} {v.title}</Link>{" "}
                      <code className="muted small">{v.scope}</code>
                    </td>
                    {clients.flatMap(byClient).map((t) => {
                      const st = STATE[t.cells[i].state];
                      const reason = t.cells[i].reason;
                      const label = `${t.client}/${t.environment}, versão ${v.version_number}: ${st.label}${reason ? ` (${reason})` : ""}`;
                      return (
                        <td key={t.id} className={`cell ${st.cls}`}>
                          {t.cells[i].state === "not_applicable"
                            ? <span aria-label={label} title={label}>{st.mark}</span>
                            : <Link to={`/databases/${t.id}`} aria-label={label} title={label}>{st.mark}</Link>}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
