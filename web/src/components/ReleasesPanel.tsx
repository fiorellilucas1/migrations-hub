import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ShowMore, useShowMore } from "./Pager";
import { HoldButton } from "./HoldButton";
import { useSession } from "../session";
import type { Release } from "../types";

const when = (s?: string | null) =>
  s ? new Date(s).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
const CLOSED_SHOWN = 8;
const OPEN_STEP = 5;
const REQS_SHOWN = 5;

/**
 * Versões agrupadas pela demanda do Jira. A aberta junta as requisições mergeadas da demanda num escopo; ninguém faz
 * deploy dela. Fechar dá o número e põe as requisições no changelog, na ordem do merge.
 */
export function ReleasesPanel({ onChanged }: { onChanged?: () => void }) {
  const { me } = useSession();
  const [items, setItems] = useState<Release[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api.listReleases().then((r) => setItems(r.items)).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  const open = (items ?? []).filter((r) => r.status !== "closed");
  const list = useShowMore(open, OPEN_STEP);

  async function close(id: number) {
    setError(null);
    try { await api.closeRelease(id); await load(); onChanged?.(); }
    catch (e) { setError((e as Error).message); }
  }

  if (!items) return error ? <div className="alert bad">{error}</div> : null;
  const closed = items.filter((r) => r.status === "closed" && r.jira_key).slice(0, CLOSED_SHOWN);
  if (!open.length && !closed.length) return null;
  return (
    <section className={`releases ${closed.length ? "two" : ""}`} aria-label="Versões por demanda">
      {error && <div className="alert bad">{error}</div>}
      <div className="panel stack" aria-label="Versões abertas">
        <div className="row">
          <h2 style={{ margin: 0 }}>Abertas{open.length > OPEN_STEP && <span className="muted"> · {open.length}</span>}</h2>
          <span className="muted small">Juntam as requisições mergeadas de uma demanda. Só vão para os bancos depois de fechadas.</span>
        </div>
        {!open.length && <p className="muted small" style={{ margin: 0 }}>Nenhuma versão aberta.</p>}
        {list.shown.map((r) => (
          <div key={r.id} className="release-row" aria-label={`Versão aberta ${r.jira_key} ${r.scope}`}>
            <div className="stack" style={{ gap: 4, minWidth: 0 }}>
              <div className="row" style={{ gap: 8 }}>
                <strong className="mono">{r.jira_key}</strong>
                <span className="ellipsis">{r.jira_summary}</span>
                <span className="badge scope">{r.scope}</span>
                {r.status === "closing" && <span className="badge run">fechando…</span>}
              </div>
              <ul className="release-reqs">
                {r.requests.slice(0, REQS_SHOWN).map((q) => (
                  <li key={q.request_id}><Link to={`/requests/${q.request_id}`}>#{q.request_id} {q.title}</Link>
                    <span className="muted small"> · {q.requester} · {when(q.merged_at)}</span></li>
                ))}
                {r.requests.length > REQS_SHOWN && (
                  <li><details><summary className="small">mais {r.requests.length - REQS_SHOWN}</summary>
                    {r.requests.slice(REQS_SHOWN).map((q) => <div key={q.request_id}><Link to={`/requests/${q.request_id}`}>#{q.request_id} {q.title}</Link></div>)}
                  </details></li>
                )}
              </ul>
            </div>
            {me?.can_merge && r.status === "open" && (
              <HoldButton label={`Segure para fechar (${r.requests.length} requisiç${r.requests.length === 1 ? "ão" : "ões"})`}
                onConfirm={() => close(r.id)} />
            )}
          </div>
        ))}
        <ShowMore hidden={list.hidden} step={OPEN_STEP} what="versões abertas" onClick={list.more} />
      </div>
      {!!closed.length && (
        <div className="panel stack" aria-label="Versões fechadas">
          <h2 style={{ margin: 0 }}>Fechadas</h2>
          {closed.map((r) => (
            <div key={r.id} className="row release-closed">
              <span className="badge brand">{r.label}</span>
              <strong className="mono">{r.jira_key}</strong>
              <span className="badge scope">{r.scope}</span>
              <span className="muted small ellipsis">
                {r.requests.map((q) => `#${q.request_id}`).join(", ")} · fechada por {r.closed_by} · {when(r.closed_at)}
              </span>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
