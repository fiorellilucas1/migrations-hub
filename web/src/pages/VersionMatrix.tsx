import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { MatrixState, MatrixTarget, VersionMatrix as Matrix } from "../types";

const STATE: Record<MatrixState, { mark: string; label: string; cls: string }> = {
  applied: { mark: "✓", label: "aplicada", cls: "ok" },
  pending: { mark: "●", label: "pendente", cls: "warn" },
  running: { mark: "↻", label: "rodando", cls: "run" },
  failed: { mark: "✗", label: "falhou", cls: "bad" },
  not_applicable: { mark: "—", label: "não se aplica", cls: "na" },
};

const appliedSet = (t: MatrixTarget) => new Set(t.cells.filter((c) => c.state === "applied").map((c) => c.version_number));

/**
 * Para cada cliente, compara cada banco fora de dev com o dev: quantas versões o dev tem e ele não (atrás)
 * e quantas ele tem e o dev não (à frente).
 */
function comparisons(targets: MatrixTarget[]) {
  const out: { key: string; text: string }[] = [];
  for (const dev of targets.filter((t) => t.environment === "dev")) {
    const inDev = appliedSet(dev);
    for (const other of targets.filter((t) => t.client === dev.client && t.id !== dev.id)) {
      const inOther = appliedSet(other);
      const behind = [...inDev].filter((v) => !inOther.has(v)).length;
      const ahead = [...inOther].filter((v) => !inDev.has(v)).length;
      const parts = [];
      if (behind) parts.push(`${behind} ${behind === 1 ? "versão" : "versões"} atrás`);
      if (ahead) parts.push(`${ahead} à frente`);
      out.push({
        key: `${dev.id}-${other.id}`,
        text: `${other.client}/${other.environment} ${parts.length ? `está ${parts.join(" e ")} de` : "está igual a"} ${dev.client}/dev`,
      });
    }
  }
  return out;
}

/** Matriz de versões: as versões nas linhas, os bancos nas colunas (agrupados por cliente), o estado em cada célula. */
export function VersionMatrix() {
  const [data, setData] = useState<Matrix | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { api.versionMatrix().then(setData).catch((e) => setError(e.message)); }, []);

  if (error) return <div className="alert bad">{error}</div>;
  if (!data) return <p className="muted">Carregando…</p>;

  const clients = [...new Set(data.targets.map((t) => t.client))];
  const byClient = (c: string) => data.targets.filter((t) => t.client === c);
  const compare = comparisons(data.targets);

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

      {compare.length > 0 && (
        <section className="panel">
          <p className="eyebrow">Comparação com o dev</p>
          <ul style={{ margin: 0, paddingLeft: 18 }}>
            {compare.map((c) => <li key={c.key}>{c.text}</li>)}
          </ul>
        </section>
      )}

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
                      const label = `${t.client}/${t.environment}, versão ${v.version_number}: ${st.label}`;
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
