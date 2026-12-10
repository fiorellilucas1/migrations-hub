import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import { api } from "../../api";
import type { JiraIssue, JiraStatus, RequestJira } from "../../types";
import { JiraStatusBadge, JiraTypeIcon, updatedAgo } from "./JiraBits";

const SEARCH_DELAY_MS = 250;
const MIN_QUERY = 2;
// A chave num texto colado: DB-312, …/browse/DB-312 ou …?selectedIssue=DB-312 (o hub confere a chave de novo).
const KEY_RE = /^[A-Za-z][A-Za-z0-9_]+-[0-9]+$/;
export function refFrom(text: string): string | null {
  const t = text.trim();
  if (KEY_RE.test(t)) return t.toUpperCase();
  const m = t.match(/[?&]selectedIssue=([A-Za-z][A-Za-z0-9_]+-[0-9]+)/) ?? t.match(/\/(?:browse|issues?)\/([A-Za-z][A-Za-z0-9_]+-[0-9]+)(?:[/?#]|$)/);
  return /^https?:\/\//i.test(t) && m ? m[1].toUpperCase() : null;
}

/**
 * Demanda do Jira na Nova requisição e no Corrigir (painel da direita, abaixo do escopo). Com o Jira ligado no hub,
 * é obrigatória: sem demanda, a requisição não sai. Sem demanda: o botão abre o modal. Com demanda: a chave, o título
 * e "Trocar" (e o X para tirar, só quando ela é opcional).
 */
export function JiraField({ value, onChange, status, reloadStatus }: {
  value: RequestJira | null; onChange: (v: RequestJira | null) => void;
  status: JiraStatus | null; reloadStatus: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [icon, setIcon] = useState<{ path: string | null; type: string | null } | null>(null);
  if (!status || (!status.configured && !value)) return null;
  const base = status.base_url;
  return (
    <div className="jira-field">
      <span className="jira-field-label">
        Demanda no Jira {status.required ? <span className="jira-required">obrigatória</span> : <span className="muted">(opcional)</span>}
      </span>
      {value ? (
        <div className="jira-linked">
          <JiraTypeIcon path={icon?.path} type={icon?.type} />
          {base ? <a className="mono" href={`${base}/browse/${value.key}`} target="_blank" rel="noopener noreferrer">{value.key}</a>
            : <span className="mono">{value.key}</span>}
          <span className="jira-linked-summary" title={value.summary}>{value.summary}</span>
          {status.configured && <button type="button" className="linklike small" onClick={() => setOpen(true)}>Trocar</button>}
          {!status.required
            ? <button type="button" className="jira-x" aria-label={`Tirar a demanda ${value.key}`} onClick={() => onChange(null)}>×</button>
            : <span />}
        </div>
      ) : (
        <button type="button" className="jira-add" onClick={() => setOpen(true)}>+ Vincular demanda do Jira</button>
      )}
      {open && (
        <JiraSearchDialog status={status} reloadStatus={reloadStatus} onClose={() => setOpen(false)}
          onPick={(i) => {
            onChange({ key: i.key, summary: i.summary });
            setIcon({ path: i.type_icon, type: i.type });
            setOpen(false);
          }} />
      )}
    </div>
  );
}

type Tab = "mine" | "all";

/**
 * O modal. Com a conta do Jira conectada: abas "Suas demandas" (o que está com a pessoa, sem as concluídas) e
 * "Todas" (vistas por último, ou a busca), resultados conforme digita, chave ou link colado, e mais páginas ao chegar
 * no fim da lista. Sem a conta: o convite para conectar e, se o hub deixar, colar o link ou a chave.
 */
export function JiraSearchDialog({ status, reloadStatus, onPick, onClose }: {
  status: JiraStatus; reloadStatus: () => void; onPick: (i: JiraIssue) => void; onClose: () => void;
}) {
  // Conectou numa outra aba: ao voltar para esta, lê o status de novo.
  useEffect(() => {
    if (status.connected) return;
    window.addEventListener("focus", reloadStatus);
    return () => window.removeEventListener("focus", reloadStatus);
  }, [status.connected, reloadStatus]);

  const onKeyDown = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); onClose(); } };
  return (
    <div className="modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="modal jira-modal" role="dialog" aria-modal="true" aria-labelledby="jira-modal-title" onKeyDown={onKeyDown}>
        <div className="modal-head">
          <h2 id="jira-modal-title">Vincular demanda do Jira</h2>
          <button type="button" className="jira-x" aria-label="Fechar" onClick={onClose}>×</button>
        </div>
        {status.connected ? <Search onPick={onPick} onClose={onClose} />
          : <NotConnected status={status} onPick={onPick} onClose={onClose} />}
      </div>
    </div>
  );
}

function Option({ issue, active, id, onHover, onPick }: {
  issue: JiraIssue; active: boolean; id: string; onHover: () => void; onPick: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (active) ref.current?.scrollIntoView?.({ block: "nearest" }); }, [active]);
  return (
    <div ref={ref} id={id} role="option" aria-selected={active} className={`jira-option ${active ? "active" : ""}`}
      onMouseEnter={onHover} onClick={onPick}>
      <JiraTypeIcon path={issue.type_icon} type={issue.type} />
      <div className="jira-option-main">
        <div className="jira-option-title"><span className="jira-option-key">{issue.key}:</span> {issue.summary}</div>
        <div className="jira-option-meta">
          {[issue.project, issue.type].filter(Boolean).join(" • ")}
          <JiraStatusBadge issue={issue} />
        </div>
      </div>
      {issue.updated && <span className="jira-option-when">Atualizado {updatedAgo(issue.updated)}</span>}
    </div>
  );
}

function Footer({ chosen, onPick, onClose }: { chosen: JiraIssue | undefined; onPick: (i: JiraIssue) => void; onClose: () => void }) {
  return (
    <div className="modal-foot">
      <span className="muted small">↑↓ escolhe · Enter vincula · Esc fecha</span>
      <span className="row" style={{ gap: 8 }}>
        <button type="button" onClick={onClose}>Cancelar</button>
        <button type="button" className="primary" disabled={!chosen} onClick={() => chosen && onPick(chosen)}>
          {chosen ? `Vincular ${chosen.key}` : "Vincular"}
        </button>
      </span>
    </div>
  );
}

function Search({ onPick, onClose }: { onPick: (i: JiraIssue) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const [tab, setTab] = useState<Tab>("mine");
  const [items, setItems] = useState<JiraIssue[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cursor, setCursor] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const sentinel = useRef<HTMLDivElement>(null);
  const term = q.trim().length >= MIN_QUERY ? q.trim() : "";
  const searchKey = `${tab}|${term}`;
  const current = useRef(searchKey);

  useEffect(() => { input.current?.focus(); }, []);
  useEffect(() => {
    current.current = searchKey;
    let live = true;  // descarta a resposta de uma busca que já foi trocada por outra
    setLoading(true); setError(null);
    const t = setTimeout(() => {
      api.searchJira(term, { mine: tab === "mine" })
        .then((r) => { if (live) { setItems(r.items); setNext(r.next); setCursor(0); list.current?.scrollTo?.({ top: 0 }); } })
        .catch((e) => { if (live) { setItems(null); setNext(null); setError((e as Error).message); } })
        .finally(() => { if (live) setLoading(false); });
    }, term ? SEARCH_DELAY_MS : 0);
    return () => { live = false; clearTimeout(t); };
  }, [searchKey, term, tab]);

  const loadMore = useCallback(() => {
    if (!next || loadingMore) return;
    const key = searchKey;
    setLoadingMore(true);
    api.searchJira(term, { mine: tab === "mine", cursor: next })
      .then((r) => {
        if (current.current !== key) return;
        setItems((old) => {
          const seen = new Set((old ?? []).map((i) => i.key));
          return [...(old ?? []), ...r.items.filter((i) => !seen.has(i.key))];
        });
        setNext(r.next);
      })
      .catch((e) => { if (current.current === key) setError((e as Error).message); })
      .finally(() => setLoadingMore(false));
  }, [next, loadingMore, searchKey, term, tab]);

  // Chegou no fim da lista rolando: carrega a próxima página.
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !next || typeof IntersectionObserver === "undefined") return;
    const obs = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) loadMore(); },
      { root: list.current, rootMargin: "80px" });
    obs.observe(el);
    return () => obs.disconnect();
  }, [next, loadMore, items]);

  const rows = items ?? [];
  const chosen = rows[cursor];
  function onKey(e: KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      if (cursor >= rows.length - 1) loadMore();
      setCursor((c) => Math.min(rows.length - 1, c + 1));
    } else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => Math.max(0, c - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); if (chosen) onPick(chosen); }
  }
  const hint = term ? null : tab === "mine"
    ? "Atribuídas a você, relatadas ou observadas, sem as concluídas."
    : "Vistas por você recentemente no Jira.";

  return (
    <div className="jira-search" onKeyDown={onKey}>
      <div className="jira-modal-search">
        <input ref={input} type="search" aria-label="Buscar demanda" value={q} onChange={(e) => setQ(e.target.value)}
          placeholder="Busque pelo título ou pela chave, ou cole o link da demanda" aria-controls="jira-results"
          aria-activedescendant={chosen ? `jira-opt-${chosen.key}` : undefined} />
        <div className="jira-tabs" role="tablist" aria-label="Quais demandas">
          <button type="button" role="tab" aria-selected={tab === "mine"} onClick={() => setTab("mine")}>Suas demandas</button>
          <button type="button" role="tab" aria-selected={tab === "all"} onClick={() => setTab("all")}>Todas</button>
          {hint && <span className="muted small">{hint}</span>}
        </div>
      </div>
      <div id="jira-results" ref={list} role="listbox" aria-label="Demandas" aria-busy={loading} className="jira-results">
        {loading && !items && <p className="muted small jira-empty">Buscando…</p>}
        {error && <div className="alert bad small">{error}</div>}
        {items && !items.length && !loading && (
          <p className="muted small jira-empty">
            {term ? <>Nenhuma demanda com "{term}"{tab === "mine" && <> entre as suas. Tente em <button type="button" className="linklike" onClick={() => setTab("all")}>Todas</button></>}.</>
              : tab === "mine" ? "Nenhuma demanda com você agora." : "Nenhuma demanda vista recentemente."}
          </p>
        )}
        {rows.map((i, k) => (
          <Option key={i.key} id={`jira-opt-${i.key}`} issue={i} active={k === cursor}
            onHover={() => setCursor(k)} onPick={() => onPick(i)} />
        ))}
        {next && (
          <div ref={sentinel} className="jira-more">
            <button type="button" className="linklike small" disabled={loadingMore} onClick={loadMore}>
              {loadingMore ? "Carregando…" : "Carregar mais"}
            </button>
          </div>
        )}
      </div>
      <Footer chosen={chosen} onPick={onPick} onClose={onClose} />
    </div>
  );
}

/** Sem a conta conectada: o convite para conectar e, com a conta de serviço do hub, colar o link ou a chave. */
function NotConnected({ status, onPick, onClose }: { status: JiraStatus; onPick: (i: JiraIssue) => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const [found, setFound] = useState<JiraIssue | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const key = refFrom(q);

  useEffect(() => {
    setFound(null); setError(null);
    if (!key) return;
    let live = true;
    setLoading(true);
    api.jiraIssue(key).then((i) => live && setFound(i))
      .catch((e) => live && setError((e as Error).message))
      .finally(() => live && setLoading(false));
    return () => { live = false; };
  }, [key]);

  return (
    <div className="jira-search" onKeyDown={(e) => { if (e.key === "Enter" && found) { e.preventDefault(); onPick(found); } }}>
      <div className="jira-connect">
        <strong>Conecte sua conta do Jira</strong>
        <span className="muted small">
          Com ela você busca pelo título e vê as suas demandas aqui. O hub só lê o Jira, com o que a sua conta já enxerga.
        </span>
        {status.can_connect
          ? <div><a className="button primary" href={api.jiraLinkUrl} target="_blank" rel="noopener noreferrer">Conectar Jira ↗</a></div>
          : <span className="muted small">A conexão com o Jira não está configurada neste hub. Fale com quem administra o hub.</span>}
      </div>
      {status.can_paste && (
        <>
          <div className="jira-modal-search">
            <span className="small">Ou cole o link (ou a chave) da demanda:</span>
            <input type="search" aria-label="Link ou chave da demanda" autoFocus value={q} onChange={(e) => setQ(e.target.value)}
              placeholder="https://…atlassian.net/browse/DB-312" />
          </div>
          <div className="jira-results" role="listbox" aria-label="Demandas">
            {q.trim() && !key && <p className="muted small jira-empty">Cole o link da demanda ou a chave (ex.: DB-312).</p>}
            {loading && <p className="muted small jira-empty">Conferindo no Jira…</p>}
            {error && <div className="alert bad small">{error}</div>}
            {found && <Option issue={found} active id={`jira-opt-${found.key}`} onHover={() => {}} onPick={() => onPick(found)} />}
          </div>
        </>
      )}
      <Footer chosen={found ?? undefined} onPick={onPick} onClose={onClose} />
    </div>
  );
}
