import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Pager } from "../components/Pager";
import { covers } from "../scope";
import { groupByRelease, groupName } from "../release";
import type { MatrixState, VersionMatrix as Matrix } from "../types";

const STATE: Record<MatrixState, { mark: string; label: string; cls: string }> = {
  applied: { mark: "✓", label: "aplicada", cls: "ok" },
  pending: { mark: "●", label: "pendente", cls: "warn" },
  blocked: { mark: "⏸", label: "espera a ordem", cls: "na" },
  running: { mark: "↻", label: "rodando", cls: "run" },
  failed: { mark: "✗", label: "falhou", cls: "bad" },
  not_applicable: { mark: "—", label: "não se aplica", cls: "na" },
};

// Estado de uma versão num banco, a partir das requisições dela: o que mais pede atenção ganha.
const WORST: MatrixState[] = ["running", "failed", "blocked", "pending", "applied", "not_applicable"];

const PER_PAGE = 20;
const REQS_SHOWN = 4;

/** As requisições da versão: as primeiras à vista, o resto recolhido. */
function VersionRequests({ items }: { items: { migration_id: number; request_id: number; title: string }[] }) {
  const link = (v: (typeof items)[number]) =>
    <Link key={v.migration_id} className="clamp" title={v.title} to={`/requests/${v.request_id}`}>#{v.request_id} {v.title}</Link>;
  return (
    <>
      {items.slice(0, REQS_SHOWN).map(link)}
      {items.length > REQS_SHOWN && <details><summary>+ {items.length - REQS_SHOWN} requisições</summary>{items.slice(REQS_SHOWN).map(link)}</details>}
    </>
  );
}

/** Matriz de versões: as versões (da demanda: 1.2, 1.2.1) nas linhas, os bancos nas colunas (agrupados por cliente), o estado em cada célula.
 * Cada banco só tem as versões dos escopos que valem para ele (o dele, o do cliente, o whitelabel do ambiente e o
 * whitelabel); o resto é "não se aplica". "Espera a ordem": pendente, mas o ambiente ou a onda anterior ainda não tem
 * a versão (o motivo fica no hover). */
export function VersionMatrix() {
  const [data, setData] = useState<Matrix | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [client, setClient] = useState("");
  const [page, setPage] = useState(1);
  useEffect(() => { api.versionMatrix().then(setData).catch((e) => setError(e.message)); }, []);

  if (error) return <div className="alert bad">{error}</div>;
  if (!data) return <p className="muted">Carregando…</p>;

  const allClients = [...new Set(data.targets.map((t) => t.client))];
  // Um cliente só: as colunas dele e as versões que valem para ele.
  const clients = client ? [client] : allClients;
  // As versões vêm da requisição mais nova para a mais antiga; uma linha por versão, com o índice das requisições dela.
  const groups = groupByRelease(data.versions.map((v, i) => ({ ...v, i })).filter((v) => !client || covers(v.scope, client)));
  const pages = Math.max(1, Math.ceil(groups.length / PER_PAGE));
  const at = Math.min(page, pages);
  const cellOf = (t: Matrix["targets"][number], idx: number[]) => {
    const cells = idx.map((i) => t.cells[i]);
    const state = WORST.find((s) => cells.some((c) => c.state === s)) ?? "not_applicable";
    return { state, reason: cells.find((c) => c.state === state && c.reason)?.reason ?? null };
  };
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


      {allClients.length > 1 && (
        <label className="inline">Cliente
          <select aria-label="Filtrar por cliente" value={client} onChange={(e) => { setClient(e.target.value); setPage(1); }}>
            <option value="">todos</option>
            {allClients.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
      )}
      <section className="panel">
        {!data.versions.length ? <p className="muted">Nenhuma versão mergeada ainda.</p> : !data.targets.length ? (
          <p className="muted">Nenhum banco de destino cadastrado.</p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="matrix">
              <thead>
                <tr>
                  <th rowSpan={2} className="version">Versão</th>
                  {clients.map((c) => <th key={c} colSpan={byClient(c).length} className="group">{c}</th>)}
                </tr>
                <tr>
                  {clients.flatMap(byClient).map((t) => (
                    <th key={t.id} className="target">
                      <Link to={`/databases/${t.id}`}>{t.environment}</Link>
                      <span className="muted small"> {t.current_release ?? "–"} · {t.pending_count} pend.</span>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {groups.slice((at - 1) * PER_PAGE, at * PER_PAGE).map((g) => {
                  const name = groupName(g);
                  return (
                    <tr key={g.key}>
                      <td className="version">
                        <strong className="mono">{name}</strong>{" "}
                        {g.jira && <code className="small">{g.jira}</code>}{" "}
                        <code className="muted small">{g.items[0].scope}</code>
                        <div className="small">
                          <VersionRequests items={g.items} />
                        </div>
                      </td>
                      {clients.flatMap(byClient).map((t) => {
                        const c = cellOf(t, g.items.map((v) => v.i));
                        const st = STATE[c.state];
                        const label = `${t.client}/${t.environment}, versão ${name}: ${st.label}${c.reason ? ` (${c.reason})` : ""}`;
                        return (
                          <td key={t.id} className={`cell ${st.cls}`}>
                            {c.state === "not_applicable"
                              ? <span aria-label={label} title={label}>{st.mark}</span>
                              : <Link to={`/databases/${t.id}`} aria-label={label} title={label}>{st.mark}</Link>}
                          </td>
                        );
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        {groups.length > PER_PAGE && !!data.targets.length && <Pager page={at} perPage={PER_PAGE} total={groups.length} onPage={setPage} />}
      </section>
    </>
  );
}
