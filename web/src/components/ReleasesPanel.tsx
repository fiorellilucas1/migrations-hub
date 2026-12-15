import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ShowMore, useShowMore } from "./Pager";
import { HoldButton } from "./HoldButton";
import { useSession } from "../session";
import { StatusBadge } from "./StatusBadge";
import type { Release, ReleaseList, ReleasePending } from "../types";

const when = (s?: string | null) =>
  s ? new Date(s).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
const CLOSED_SHOWN = 8;
const OPEN_STEP = 5;
const REQS_SHOWN = 5;
const POLL_MS = 2000;

/**
 * Versões agrupadas pela demanda do Jira. A aberta junta as requisições aprovadas da demanda num escopo (e mostra as
 * que ainda estão em andamento); ninguém faz deploy dela. Fechar testa a versão inteira, se a main mudou desde o último
 * check, dá o número e põe as requisições no changelog, na ordem em que entraram.
 */
export function ReleasesPanel({ onChanged }: { onChanged?: () => void }) {
  const { me } = useSession();
  const [data, setData] = useState<ReleaseList | null>(null);
  const items = data?.items ?? null;
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api.listReleases().then(setData).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);
  // Com uma versão fechando (em teste), consulta de novo até ela fechar ou reabrir; aí atualiza o resto da tela.
  const closing = !!items?.some((r) => r.status === "closing");
  const wasClosing = useRef(false);
  useEffect(() => {
    if (wasClosing.current && !closing) onChanged?.();
    wasClosing.current = closing;
    if (!closing) return;
    const t = setInterval(load, POLL_MS);
    return () => clearInterval(t);
  }, [closing, load, onChanged]);

  const open = (items ?? []).filter((r) => r.status !== "closed");
  const list = useShowMore(open, OPEN_STEP);

  async function close(id: number, leavePending: boolean) {
    setError(null);
    try { await api.closeRelease(id, leavePending); await load(); onChanged?.(); }
    catch (e) { setError((e as Error).message); }
  }

  if (!items) return error ? <div className="alert bad">{error}</div> : null;
  const closed = items.filter((r) => r.status === "closed" && r.jira_key).slice(0, CLOSED_SHOWN);
  const upcoming = data?.upcoming ?? [];
  if (!open.length && !closed.length && !upcoming.length) return null;
  return (
    <section className={`releases ${closed.length ? "two" : ""}`} aria-label="Versões por demanda">
      {error && <div className="alert bad">{error}</div>}
      <div className="panel stack" aria-label="Versões abertas">
        <div className="row">
          <h2 style={{ margin: 0 }}>Abertas{open.length > OPEN_STEP && <span className="muted"> · {open.length}</span>}</h2>
          <span className="muted small">Juntam as requisições aprovadas de uma demanda. Só vão para os bancos depois de fechadas.</span>
        </div>
        {!open.length && !upcoming.length && <p className="muted small" style={{ margin: 0 }}>Nenhuma versão aberta.</p>}
        {list.shown.map((r) => (
          <div key={r.id} className="release-row" aria-label={`Versão aberta ${r.jira_key} ${r.scope}`}>
            <div className="stack" style={{ gap: 4, minWidth: 0 }}>
              <div className="row" style={{ gap: 8 }}>
                <strong className="mono">{r.jira_key}</strong>
                <span className="ellipsis">{r.jira_summary}</span>
                <span className="badge scope">{r.scope}</span>
                {r.parent_label && <span className="badge">patch da {r.parent_label}</span>}
                {r.status === "closing" && <span className="badge run">testando para fechar…</span>}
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
              <PendingList items={r.pending} />
              {me?.can_approve && r.status === "open" && <RemoveRequest release={r} onDone={() => { load(); onChanged?.(); }} />}
              {r.close_error && <div className="alert bad" role="alert"><strong>Não fechou.</strong> {r.close_error}</div>}
            </div>
            {me?.can_merge && r.status === "open" && <CloseRelease release={r} onClose={(leave) => close(r.id, leave)} />}
          </div>
        ))}
        {upcoming.map((u) => (
          <div key={`${u.jira_key} ${u.scope}`} className="release-row" aria-label={`Sem aprovadas ${u.jira_key} ${u.scope}`}>
            <div className="stack" style={{ gap: 4, minWidth: 0 }}>
              <div className="row" style={{ gap: 8 }}>
                <strong className="mono">{u.jira_key}</strong>
                <span className="ellipsis">{u.jira_summary}</span>
                <span className="badge scope">{u.scope}</span>
              </div>
              <PendingList items={u.pending} />
            </div>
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

/** As requisições da demanda que ainda não foram aprovadas. */
function PendingList({ items }: { items: ReleasePending[] }) {
  if (!items.length) return null;
  return (
    <ul className="release-reqs" aria-label="Em andamento">
      {items.slice(0, REQS_SHOWN).map((q) => (
        <li key={q.request_id}><Link className="muted" to={`/requests/${q.request_id}`}>#{q.request_id} {q.title}</Link>{" "}
          <StatusBadge status={q.status} /></li>
      ))}
      {items.length > REQS_SHOWN && <li className="muted small">mais {items.length - REQS_SHOWN} em andamento</li>}
    </ul>
  );
}

/** Fechar segurando. Com requisição da demanda em andamento, pede para confirmar que ela fica para um patch. */
function CloseRelease({ release: r, onClose }: { release: Release; onClose: (leavePending: boolean) => void }) {
  const [leave, setLeave] = useState(false);
  const n = r.pending.length;
  return (
    <div className="stack" style={{ gap: 6, maxWidth: 320 }}>
      {n > 0 && (
        <label className="inline small">
          <input type="checkbox" checked={leave} onChange={(e) => setLeave(e.target.checked)} />
          Fechar sem {n === 1 ? "a que está" : `as ${n} que estão`} em andamento ({n === 1 ? "vai" : "vão"} para um patch)
        </label>
      )}
      <HoldButton label={`Segure para fechar (${r.requests.length} requisiç${r.requests.length === 1 ? "ão" : "ões"})`}
        disabled={n > 0 && !leave} onConfirm={() => onClose(leave)} />
    </div>
  );
}

/** Tirar da versão uma requisição já aprovada: ela fica reprovada com o motivo, e quem pediu pode corrigir. */
function RemoveRequest({ release: r, onDone }: { release: Release; onDone: () => void }) {
  const [picked, setPicked] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  async function remove() {
    setError(null);
    try { await api.removeFromRelease(r.id, Number(picked), reason.trim()); setPicked(""); setReason(""); onDone(); }
    catch (e) { setError((e as Error).message); }
  }
  return (
    <details className="small">
      <summary className="muted">Tirar uma requisição da versão</summary>
      <div className="stack" style={{ gap: 8, marginTop: 8, maxWidth: 420 }}>
        <select aria-label="Requisição para tirar" value={picked} onChange={(e) => setPicked(e.target.value)}>
          <option value="">Escolha a requisição</option>
          {r.requests.map((q) => <option key={q.request_id} value={q.request_id}>#{q.request_id} {q.title}</option>)}
        </select>
        <input aria-label="Motivo para tirar" placeholder="Motivo (obrigatório)" value={reason} onChange={(e) => setReason(e.target.value)} />
        <span className="muted">Ela fica reprovada com o motivo, e quem pediu pode corrigir.</span>
        {error && <div className="alert bad" role="alert">{error}</div>}
        <HoldButton tone="danger" label="Segure para tirar da versão" disabled={!picked || !reason.trim()} onConfirm={remove} />
      </div>
    </details>
  );
}
