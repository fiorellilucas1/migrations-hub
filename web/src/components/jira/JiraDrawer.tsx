import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { api } from "../../api";
import type { JiraIssueDetails } from "../../types";
import { fmtTime } from "../CheckRunView";
import { Adf } from "./Adf";
import { JiraAvatar, JiraStatusBadge, JiraTypeIcon } from "./JiraBits";

const WIDTH_KEY = "hub.jiraDrawerWidth";
const MIN_WIDTH = 420;
const DEFAULT_WIDTH = 560;
/** A largura cabe na janela: no mínimo 420 px e deixando 80 px da página à esquerda. */
const clampWidth = (w: number) => Math.round(Math.max(MIN_WIDTH, Math.min(w, window.innerWidth - 80)));
const savedWidth = () => {
  const w = Number(localStorage.getItem(WIDTH_KEY));
  return Number.isFinite(w) && w > 0 ? w : DEFAULT_WIDTH;
};

type Filter = "all" | "indeterminate" | "new" | "done";
const FILTERS: { id: Filter; label: string; count: (c: NonNullable<JiraIssueDetails["children"]>) => number }[] = [
  { id: "all", label: "Todas", count: (c) => c.total },
  { id: "indeterminate", label: "Em andamento", count: (c) => c.in_progress },
  { id: "new", label: "A fazer", count: (c) => c.todo },
  { id: "done", label: "Concluídas", count: (c) => c.done },
];

/**
 * A gaveta da direita nos detalhes da requisição: a demanda do Jira inteira sem sair do hub (campos, descrição,
 * comentários). Se ela faz parte de um épico, o épico aparece logo abaixo do título; se ela é um épico, vêm as
 * demandas dele. Clicar no épico ou numa demanda abre ela na própria gaveta, com "voltar". A borda da esquerda
 * arrasta (ou setas, com o foco nela) para mudar a largura, que o navegador guarda; o botão ⤢ põe em tela cheia.
 */
export function JiraDrawer({ issueKey, onClose }: { issueKey: string; onClose: () => void }) {
  const [stack, setStack] = useState([issueKey]);
  const key = stack[stack.length - 1];
  const [data, setData] = useState<JiraIssueDetails | null>(null);
  const [error, setError] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(() => clampWidth(savedWidth()));
  const [full, setFull] = useState(false);
  const saveWidth = (w: number) => { const c = clampWidth(w); setWidth(c); localStorage.setItem(WIDTH_KEY, String(c)); };

  const startDrag = (e: PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    const handle = e.currentTarget;
    handle.setPointerCapture?.(e.pointerId);
    document.body.classList.add("resizing");
    const move = (ev: globalThis.PointerEvent) => setWidth(clampWidth(window.innerWidth - ev.clientX));
    const up = (ev: globalThis.PointerEvent) => {
      saveWidth(window.innerWidth - ev.clientX);
      document.body.classList.remove("resizing");
      handle.removeEventListener("pointermove", move);
      handle.removeEventListener("pointerup", up);
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up);
  };
  const onHandleKey = (e: KeyboardEvent) => {
    const step = e.shiftKey ? 80 : 20;
    if (e.key === "ArrowLeft") { e.preventDefault(); saveWidth(width + step); }
    if (e.key === "ArrowRight") { e.preventDefault(); saveWidth(width - step); }
  };

  useEffect(() => { closeRef.current?.focus(); }, []);
  // Esc fecha mesmo quando o foco saiu da gaveta (o botão "voltar" some ao voltar para a primeira demanda).
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); onClose(); } };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  useEffect(() => {
    let alive = true;
    setData(null); setError(null);
    bodyRef.current?.scrollTo?.({ top: 0 });
    api.jiraIssueDetails(key).then((d) => alive && setData(d)).catch((e) => alive && setError(e.message));
    return () => { alive = false; };
  }, [key]);

  const open = (k: string) => setStack((s) => [...s, k]);
  const back = () => { setStack((s) => s.slice(0, -1)); closeRef.current?.focus(); };

  return (
    <div className={`drawer-backdrop ${full ? "full" : ""}`} onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside className={`drawer jira-drawer ${full ? "full" : ""}`} role="dialog" aria-modal="true"
        aria-labelledby="jira-drawer-title" style={full ? undefined : { width }}>
        {!full && (
          <div className="drawer-resize" role="separator" aria-orientation="vertical" aria-label="Largura da gaveta"
            aria-valuenow={width} aria-valuemin={MIN_WIDTH} tabIndex={0} title="Arraste para mudar a largura"
            onPointerDown={startDrag} onKeyDown={onHandleKey} onDoubleClick={() => saveWidth(DEFAULT_WIDTH)} />
        )}
        <div className="drawer-head">
          <div className="row jira-drawer-bar">
            {stack.length > 1 && <button type="button" className="jira-back" onClick={back}>← {stack[stack.length - 2]}</button>}
            {data && <JiraTypeIcon path={data.type_icon} type={data.type} />}
            <code className="jira-key">{key}</code>
            {data && <JiraStatusBadge issue={data} />}
            {data && <span className="muted small jira-drawer-meta">{[data.type, data.project].filter(Boolean).join(" · ")}</span>}
            <button type="button" className="jira-x jira-full" aria-pressed={full}
              aria-label={full ? "Sair da tela cheia" : "Tela cheia"} title={full ? "Sair da tela cheia" : "Tela cheia"}
              onClick={() => setFull((f) => !f)}>{full ? "⤡" : "⤢"}</button>
            <button ref={closeRef} type="button" className="jira-x" aria-label="Fechar" onClick={onClose}>×</button>
          </div>
          <h2 id="jira-drawer-title">{data?.summary ?? (error ? "Não deu para abrir a demanda" : "Carregando…")}</h2>
          {data?.epic && (
            <button type="button" className="jira-epic-link" onClick={() => open(data.epic!.key)}>
              <JiraTypeIcon path={data.epic.type_icon} type={data.epic.type} />
              <span className="jira-epic-text">
                <span className="small">Faz parte de {data.epic.type ? `${data.epic.type} ` : "um épico "}</span>
                <span><code className="jira-key">{data.epic.key}</code> {data.epic.summary}</span>
              </span>
              <span aria-hidden="true">›</span>
            </button>
          )}
          {data?.children && <Progress c={data.children} />}
        </div>

        <div className="drawer-body" ref={bodyRef}>
          {error && <div className="alert bad">{error}</div>}
          {data && <Body d={data} onOpen={open} />}
        </div>

        {data && (
          <div className="drawer-foot">
            <span className="muted small">Lido do Jira agora</span>
            <a className="button primary jira-open" href={data.url} target="_blank" rel="noopener noreferrer">
              <img src="/jira.svg" alt="" width={16} height={16} />Abrir no Jira</a>
          </div>
        )}
      </aside>
    </div>
  );
}

function Progress({ c }: { c: NonNullable<JiraIssueDetails["children"]> }) {
  const seg = (n: number, cls: string) => n > 0 && <span className={cls} style={{ flex: n }} />;
  return (
    <div className="jira-progress" aria-label={`${c.done} concluídas, ${c.in_progress} em andamento, ${c.todo} a fazer`}>
      <div className="jira-progress-bar" aria-hidden="true">
        {c.total ? <>{seg(c.done, "done")}{seg(c.in_progress, "progress")}{seg(c.todo, "todo")}</> : <span className="todo" style={{ flex: 1 }} />}
      </div>
      <span className="small muted">{c.done} concluídas · {c.in_progress} em andamento · {c.todo} a fazer</span>
    </div>
  );
}

function Body({ d, onOpen }: { d: JiraIssueDetails; onOpen: (k: string) => void }) {
  const isEpic = !!d.children;
  const [full, setFull] = useState(!isEpic);
  useEffect(() => { setFull(!isEpic); }, [d.key, isEpic]);
  return (
    <>
      <dl className="jira-fields">
        <div><dt>Responsável</dt><dd className="jira-person"><JiraAvatar person={d.assignee} size={20} />{d.assignee?.name ?? "Ninguém"}</dd></div>
        <div><dt>Relator</dt><dd className="jira-person"><JiraAvatar person={d.reporter} size={20} />{d.reporter?.name ?? "—"}</dd></div>
        <div><dt>Prioridade</dt><dd>{d.priority ?? "—"}</dd></div>
        <div><dt>Rótulos</dt><dd>{d.labels.length ? d.labels.map((l) => <code key={l}>{l}</code>) : "—"}</dd></div>
        <div><dt>Criada</dt><dd>{fmtTime(d.created)}</dd></div>
        <div><dt>Atualizada</dt><dd>{fmtTime(d.updated)}</dd></div>
      </dl>

      {d.children && <Children c={d.children} onOpen={onOpen} />}

      <section className="jira-section" aria-label="Descrição">
        <p className="eyebrow">Descrição</p>
        <div className={full ? "" : "jira-clamp"}><Adf doc={d.description} /></div>
        {!full && d.description && <button type="button" className="linklike" onClick={() => setFull(true)}>Ver descrição inteira</button>}
      </section>

      <section className="jira-section" aria-label="Comentários">
        <p className="eyebrow">Comentários</p>
        {!d.comments.length && <p className="muted">Nenhum comentário.</p>}
        {d.comments.map((c, i) => (
          <article key={i} className="jira-comment">
            <div className="row"><JiraAvatar person={c.author} size={24} /><strong>{c.author?.name ?? "Alguém"}</strong>
              <span className="muted small">{fmtTime(c.created)}</span></div>
            <Adf doc={c.body} />
          </article>
        ))}
      </section>
    </>
  );
}

function Children({ c, onOpen }: { c: NonNullable<JiraIssueDetails["children"]>; onOpen: (k: string) => void }) {
  const [filter, setFilter] = useState<Filter>("all");
  const items = filter === "all" ? c.items : c.items.filter((i) => i.status_category === filter);
  return (
    <section className="jira-section" aria-label="Demandas do épico">
      <div className="row jira-children-head">
        <p className="eyebrow">Demandas do épico</p>
        <div className="jira-chips" role="group" aria-label="Filtrar por status">
          {FILTERS.filter((f) => f.id === "all" || f.count(c) > 0).map((f) => (
            <button key={f.id} type="button" aria-pressed={filter === f.id} onClick={() => setFilter(f.id)}>
              {f.label} {f.count(c)}
            </button>
          ))}
        </div>
      </div>
      {!c.items.length && <p className="muted">Nenhuma demanda neste épico.</p>}
      <ul className="jira-children">
        {items.map((i) => (
          <li key={i.key}>
            <button type="button" onClick={() => onOpen(i.key)}>
              <JiraTypeIcon path={i.type_icon} type={i.type} />
              <code className="jira-key">{i.key}</code>
              <span className="jira-child-title">{i.summary}</span>
              <JiraStatusBadge issue={i} />
              <JiraAvatar person={i.assignee} size={24} />
            </button>
          </li>
        ))}
      </ul>
      {c.more && <p className="muted small">O épico tem mais demandas: veja todas no Jira.</p>}
    </section>
  );
}
