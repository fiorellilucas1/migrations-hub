import { useCallback, useEffect, useState, type ReactNode } from "react";
import { describeScope, scopeKind } from "../scope";
import { Link } from "react-router-dom";
import { SkeletonRows } from "../components/Skeleton";
import { api } from "../api";
import { SqlBlock } from "../components/Code";
import { batchesOf, resultOf } from "../components/CheckRunView";
import { Pager } from "../components/Pager";
import { useSession } from "../session";
import type { CheckRun, DriftFix, Page, RequestDetail, ReviewQueueItem } from "../types";

/** Quantas requisições aparecem por página na lista da esquerda. */
export const PER_PAGE = 7;

const STEP_LABEL: Record<string, string> = { passed: "passou", failed: "falhou", skipped: "pulado" };

/** "há 12 min", "há 3 h", "há 2 dias": quanto tempo a requisição espera. */
export function waiting(since: string, now = Date.now()): string {
  const min = Math.max(0, Math.round((now - new Date(since).getTime()) / 60000));
  if (min < 60) return `há ${min} min`;
  const h = Math.round(min / 60);
  return h < 24 ? `há ${h} h` : `há ${Math.round(h / 24)} dia${Math.round(h / 24) > 1 ? "s" : ""}`;
}

function flags(item: ReviewQueueItem) {
  const warnings = item.migration.warnings ?? [];
  return {
    warnings, irreversible: warnings.some((w) => w.rule === "irreversible"), outdated: item.migration.check_outdated,
    ai: item.request.created_via === "mcp",
  };
}

const ICON = {
  spark: ["M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z", "M19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7L19 16z"],
  alert: ["M12 3L2 20h20L12 3z", "M12 10v4", "M12 17.5v.01"],
  // linhas e pontos ocupando a mesma altura dos outros ícones (os pontos são anéis de raio 1, que viram bolinhas sólidas)
  list: ["M9 5h11", "M9 12h11", "M9 19h11", "M4.5 4a1 1 0 1 0 0 2a1 1 0 1 0 0-2", "M4.5 11a1 1 0 1 0 0 2a1 1 0 1 0 0-2",
    "M4.5 18a1 1 0 1 0 0 2a1 1 0 1 0 0-2"],
  refresh: ["M21 12a9 9 0 1 1-3-6.7", "M21 4v5h-5"],
};

/** Card de aviso do resumo: ícone, título e uma linha de apoio, no tom do aviso. Todos com o mesmo tamanho. */
function NoteCard({ tone, title, icon, children }: { tone: "ai" | "warn" | "bad"; title: string; icon: string[]; children: ReactNode }) {
  return (
    <div className={`note-card ${tone}`}>
      <span className="note-card-icon">
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"
          strokeLinejoin="round" aria-hidden="true">
          {icon.map((d) => <path key={d} d={d} />)}
        </svg>
      </span>
      <span className="stack" style={{ gap: 1, minWidth: 0 }}>
        <strong>{title}</strong>
        <span className="small">{children}</span>
      </span>
    </div>
  );
}

/**
 * Fila do DBA (layout C): a lista à esquerda e, à direita, o resumo da requisição escolhida (SQL do dry-run e os
 * passos do último check). A decisão é tomada no detalhe, onde estão o log e o formulário.
 */
export function ReviewQueue() {
  const { me } = useSession();
  const [items, setItems] = useState<ReviewQueueItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [query, setQuery] = useState("");
  // A API devolve a fila em páginas por cursor; junta todas, e a paginação da tela é feita aqui.
  const load = useCallback(async () => {
    try {
      const all: ReviewQueueItem[] = [];
      let cursor: string | null = null;
      do {
        const p: Page<ReviewQueueItem> = await api.reviewQueue(cursor);
        all.push(...p.items);
        cursor = p.next_cursor ?? null;
      } while (cursor);
      setItems(all);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);
  useEffect(() => { load(); }, [load]);

  if (me && me.role !== "dba") return <div className="alert warn">A fila de revisão é só para DBA.</div>;
  if (error) return <div className="alert bad">{error}</div>;
  if (!items) return <section className="panel list"><SkeletonRows rows={5} /></section>;

  const term = query.trim().toLowerCase();
  const found = !term ? items : items.filter(({ request: r }) =>
    [`#${r.id}`, r.title, r.scope, r.requester.github_login, r.jira?.key ?? ""].some((s) => s.toLowerCase().includes(term)));
  const pages = Math.max(1, Math.ceil(found.length / PER_PAGE));
  const at = Math.min(page, pages);
  const pageItems = found.slice((at - 1) * PER_PAGE, at * PER_PAGE);
  const current = pageItems.find((i) => i.request.id === selected) ?? pageItems[0] ?? null;
  const goTo = (n: number) => { setPage(n); setSelected(null); };
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="page-head">
        <h1>Fila do DBA</h1>
        <p className="muted small" style={{ margin: 0 }}>Escolha uma requisição para ver o resumo; a decisão é tomada no detalhe.</p>
      </div>
      <DriftFixQueue />
      {!items.length ? <section className="panel"><p className="muted">Nada para revisar.</p></section> : (
        <div className="queue-layout">
          <nav className="queue-list" aria-label="Requisições aguardando decisão">
            <span className="eyebrow">Aguardando decisão · {term ? `${found.length} de ${items.length}` : items.length}</span>
            {(items.length > PER_PAGE || query) && (
              <input type="search" className="queue-search" aria-label="Buscar na fila" placeholder="Buscar: título, #17, escopo, autor…"
                value={query} onChange={(e) => { setQuery(e.target.value); goTo(1); }} />
            )}
            {!found.length && <p className="muted small" style={{ margin: 0, padding: "8px 10px" }}>Nada na fila com “{query.trim()}”.</p>}
            {pageItems.map((item) => {
              const { request: r } = item;
              const f = flags(item);
              const on = current?.request.id === r.id;
              return (
                <button key={item.migration.id} type="button" className={`queue-item ${on ? "on" : ""}`} aria-pressed={on}
                  onClick={() => setSelected(r.id)}>
                  <span className="row spread" style={{ gap: 8, flexWrap: "nowrap" }}>
                    <strong className="ellipsis">#{r.id} {r.title}</strong>
                    <span className="muted small" style={{ flex: "none" }}>{waiting(item.migration.created_at)}</span>
                  </span>
                  <span className="row queue-meta">
                    <span className={`badge ${scopeKind(r.scope) === "client" ? "scope" : ""}`} title={describeScope(r.scope)}>{r.scope}</span>
                    <span className="small ellipsis queue-who" title={r.requester.github_login}>{r.requester.github_login}</span>
                    <span className="row" style={{ gap: 4, marginLeft: "auto" }}>
                      {f.irreversible && <span className="badge warn">irreversível</span>}
                      {f.warnings.length > 0 && !f.irreversible && <span className="badge warn">aviso</span>}
                      {f.outdated && <span className="badge warn">check desatualizado</span>}
                    </span>
                  </span>
                </button>
              );
            })}
            {found.length > PER_PAGE && <Pager compact page={at} perPage={PER_PAGE} total={found.length} onPage={goTo} />}
          </nav>
          {current && <QueuePreview key={current.migration.id} item={current} />}
        </div>
      )}
    </div>
  );
}

function QueuePreview({ item }: { item: ReviewQueueItem }) {
  const { request: r, migration: m } = item;
  const [detail, setDetail] = useState<RequestDetail | null>(null);
  useEffect(() => { api.getRequest(r.id).then(setDetail).catch(() => setDetail(null)); }, [r.id]);
  const runs: CheckRun[] = detail?.migrations.find((x) => x.id === m.id)?.check_runs ?? [];
  const batch = batchesOf(runs)[0] ?? [];          // a rodada mais recente: um check por banco
  const steps = batch.flatMap((b) => (resultOf(b).steps ?? []).map((s) => ({ ...s, scope: b.scope ?? undefined })));
  const baseline = batch.map((b) => resultOf(b).baseline && (batch.length > 1 ? `${b.scope}: ${resultOf(b).baseline}` : resultOf(b).baseline))
    .filter(Boolean).join(", ") || undefined;
  const f = flags(item);
  return (
    <section className="queue-preview" aria-label={`Resumo da requisição ${r.id}`}>
      <header className="queue-preview-head">
        <div className="stack" style={{ gap: 4, flex: "1 1 0", minWidth: 0 }}>
          <h2 className="clamp" title={r.title} style={{ margin: 0, fontSize: 17 }}>#{r.id} {r.title}</h2>
          <span className="muted small">
            {r.requester.github_login} · {r.mode === "guided" ? "guiado" : "SQL"} · commit <code>{m.commit_sha.slice(0, 7)}</code> · {r.scope}
          </span>
          {(f.ai || f.irreversible || f.warnings.length > 0 || f.outdated) && (
            <span className="queue-notes">
              {f.ai && (
                <NoteCard tone="ai" title="Feita por IA" icon={ICON.spark}>via MCP · confira o SQL gerado antes de aprovar</NoteCard>
              )}
              {f.irreversible && (
                <NoteCard tone="warn" title="Operação irreversível" icon={ICON.alert}>não dá para desfazer · exige confirmação ao aprovar</NoteCard>
              )}
              {f.warnings.length > 0 && (
                <NoteCard tone="warn" title={`${f.warnings.length} aviso(s) de lint`} icon={ICON.list}>confira os achados no detalhe</NoteCard>
              )}
              {f.outdated && (
                <NoteCard tone="warn" title="Check desatualizado" icon={ICON.refresh}>entrou versão nova · rode de novo</NoteCard>
              )}
            </span>
          )}
        </div>
        <Link className="button primary" to={`/requests/${r.id}`}>Abrir para decidir</Link>
      </header>
      <div className="queue-preview-body">
        <div className="stack">
          <span className="eyebrow">SQL do dry-run</span>
          {m.generated_sql ? <SqlBlock sql={m.generated_sql} /> : <p className="muted small">Nenhum check gerou SQL ainda.</p>}
        </div>
        <div className="stack">
          <span className="eyebrow">Checks</span>
          {!detail ? <span className="muted small">Carregando…</span> : !steps.length ? <span className="muted small">Sem passos.</span> : (
            <ul className="queue-steps">
              {steps.map((s) => (
                <li key={`${s.scope}-${s.name}`}><span>{batch.length > 1 ? `${s.scope} · ${s.name}` : s.name}</span><span className={s.status === "passed" ? "ok-text" : s.status === "failed" ? "bad-text" : "muted"}>{STEP_LABEL[s.status] ?? s.status}</span></li>
              ))}
            </ul>
          )}
          {baseline && <span className="muted small queue-baseline">Baseline {baseline}</span>}
        </div>
      </div>
    </section>
  );
}

/** Correções de drift esperando o DBA: abertas sozinhas quando a comparação de um banco dá amarelo. */
function DriftFixQueue() {
  const [fixes, setFixes] = useState<DriftFix[]>([]);
  useEffect(() => { api.listDriftFixes().then((r) => setFixes(r.items)).catch(() => setFixes([])); }, []);
  if (!fixes.length) return null;
  return (
    <section className="panel stack" aria-label="Correções de drift">
      <span className="eyebrow">Correções de drift · {fixes.length}</span>
      {fixes.map((f) => (
        <div key={f.id} className="row">
          <Link to={`/databases/${f.target_database_id}#drift`}>Correção #{f.id} · {f.client}/{f.environment}</Link>
          <span className={`badge ${f.environment === "prod" ? "env-prod" : ""}`}>{f.environment}</span>
          <span className="muted small">desfazer o drift no banco · {waiting(f.created_at)}</span>
        </div>
      ))}
    </section>
  );
}
