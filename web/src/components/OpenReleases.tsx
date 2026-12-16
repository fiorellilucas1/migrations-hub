import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ShowMore, useShowMore } from "./Pager";
import { HoldButton } from "./HoldButton";
import { Icon } from "./Icon";
import { useSession } from "../session";
import { StatusBadge } from "./StatusBadge";
import type { Release, ReleaseList, ReleasePending } from "../types";

const STEP = 10;
const REQS_SHOWN = 5;
const POLL_MS = 2000;
const when = (s?: string | null) =>
  s ? new Date(s).toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/**
 * As versões em preparo, uma linha por demanda do Jira e escopo. Em cima, as que têm requisição aprovada (já dá para
 * fechar); embaixo, as que só têm requisição em andamento. Fechar testa a versão inteira, se a main mudou desde o
 * último check, dá o número e põe as requisições no changelog, na ordem em que entraram.
 */
export function OpenReleases({ data, reload, onClosed }: { data: ReleaseList; reload: () => Promise<unknown>; onClosed: () => void }) {
  const { me } = useSession();
  const [error, setError] = useState<string | null>(null);
  const open = data.items.filter((r) => r.status !== "closed");
  // Com uma versão fechando (em teste), consulta de novo até ela fechar ou reabrir; aí atualiza as fechadas.
  const closing = open.some((r) => r.status === "closing");
  const wasClosing = useRef(false);
  useEffect(() => {
    if (wasClosing.current && !closing) onClosed();
    wasClosing.current = closing;
    if (!closing) return;
    const t = setInterval(reload, POLL_MS);
    return () => clearInterval(t);
  }, [closing, reload, onClosed]);
  const ready = useShowMore(open, STEP);
  const doing = useShowMore(data.upcoming, STEP);

  async function close(id: number, leavePending: boolean) {
    setError(null);
    try { await api.closeRelease(id, leavePending); await reload(); onClosed(); }
    catch (e) { setError((e as Error).message); }
  }

  return (
    <section className="panel v-panel" aria-label="Versões em preparo">
      {error && <div className="alert bad" role="alert">{error}</div>}
      {!open.length && !data.upcoming.length && <p className="muted" style={{ margin: 0 }}>Nenhuma versão em preparo.</p>}
      {open.length > 0 && <>
        <h2>Já dá para fechar</h2>
        <div className="v-list">
          {ready.shown.map((r, i) => (
            <Demand key={r.id} label={`Versão aberta ${r.jira_key} ${r.scope}`} jira={r.jira_key} title={r.jira_summary} scope={r.scope} coming
              start={i === 0 || r.status === "closing" || !!r.close_error}
              badges={<>{r.parent_label && <span className="badge">patch da {r.parent_label}</span>}
                {r.close_error && <span className="badge bad">não fechou</span>}
                {r.status === "closing" && <span className="badge run">testando para fechar…</span>}</>}
              note={<><span className="ok">{plural(r.requests.length, "aprovada", "aprovadas")}</span>{r.pending.length > 0 && <span className="warn">{r.pending.length} em andamento</span>}</>}>
              {r.close_error && <div className="alert bad" role="alert"><strong>Não fechou.</strong> {r.close_error}</div>}
              <div className="v-open">
                <div className="stack" style={{ gap: 8, minWidth: 0 }}>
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
                  {me?.can_approve && r.status === "open" && <RemoveRequest release={r} onDone={reload} />}
                </div>
                {me?.can_merge && r.status === "open" && <CloseRelease release={r} onClose={(leave) => close(r.id, leave)} />}
              </div>
            </Demand>
          ))}
        </div>
        <ShowMore hidden={ready.hidden} step={STEP} what="versões" onClick={ready.more} />
      </>}
      {data.upcoming.length > 0 && <>
        <h2 className={open.length ? "v-next" : undefined}>Ainda em andamento</h2>
        <div className="v-list">
          {doing.shown.map((u) => (
            <Demand key={`${u.jira_key} ${u.scope}`} label={`Sem aprovadas ${u.jira_key} ${u.scope}`} jira={u.jira_key} title={u.jira_summary} scope={u.scope}
              note={<span className="warn">{u.pending.length} em andamento</span>}>
              <PendingList items={u.pending} />
            </Demand>
          ))}
        </div>
        <ShowMore hidden={doing.hidden} step={STEP} what="demandas" onClick={doing.more} />
      </>}
    </section>
  );
}

/** Uma demanda, que abre e fecha. `start`: já nasce aberta; se passar a pedir atenção depois, abre sozinha. */
function Demand({ label, jira, title, scope, badges, note, start = false, coming = false, children }: {
  label: string; jira: string | null; title: string | null; scope: string; badges?: ReactNode; note: ReactNode;
  start?: boolean; coming?: boolean; children: ReactNode;
}) {
  const [on, setOn] = useState(start);
  useEffect(() => { if (start) setOn(true); }, [start]);
  return (
    <div className={`v-demand ${coming ? "coming" : ""}`} role="group" aria-label={label}>
      <button type="button" className="v-row" aria-expanded={on} onClick={() => setOn(!on)}>
        <strong className="mono">{jira ?? "sem demanda"}</strong>
        <span className="v-main">
          <span className="v-title">{title} {scope !== "whitelabel" && <span className="muted small">só {scope}</span>}</span>
          {badges}
          <span className="v-note">{note}</span>
        </span>
        <Icon name="down" size={16} className={on ? "flip" : undefined} />
      </button>
      {on && <div className="v-body">{children}</div>}
    </div>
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
