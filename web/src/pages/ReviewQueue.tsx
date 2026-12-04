import { useCallback, useEffect, useState } from "react";
import { describeScope, scopeKind } from "../scope";
import { Link } from "react-router-dom";
import { api } from "../api";
import { SqlBlock } from "../components/Code";
import { batchesOf, resultOf } from "../components/CheckRunView";
import { useSession } from "../session";
import type { CheckRun, RequestDetail, ReviewQueueItem } from "../types";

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
  return { warnings, irreversible: warnings.some((w) => w.rule === "irreversible"), outdated: item.migration.check_outdated };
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
  const load = useCallback(() => api.reviewQueue().then((p) => setItems(p.items)).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  if (me && me.role !== "dba") return <div className="alert warn">A fila de revisão é só para DBA.</div>;
  if (error) return <div className="alert bad">{error}</div>;
  if (!items) return <p className="muted">Carregando…</p>;

  const current = items.find((i) => i.request.id === selected) ?? items[0] ?? null;
  return (
    <div className="stack" style={{ gap: 16 }}>
      <div className="page-head">
        <h1>Fila do DBA</h1>
        <p className="muted small" style={{ margin: 0 }}>Escolha uma requisição para ver o resumo; a decisão é tomada no detalhe.</p>
      </div>
      {!items.length ? <section className="panel"><p className="muted">Nada para revisar.</p></section> : (
        <div className="queue-layout">
          <nav className="queue-list" aria-label="Requisições aguardando decisão">
            <span className="eyebrow">Aguardando decisão · {items.length}</span>
            {items.map((item) => {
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
                  <span className="row" style={{ gap: 6 }}>
                    <span className={`badge ${scopeKind(r.scope) === "db" ? "scope" : ""}`} title={describeScope(r.scope)}>{r.scope}</span>
                    <span className="small">{r.requester.github_login}</span>
                    <span className="row" style={{ gap: 4, marginLeft: "auto" }}>
                      {f.irreversible && <span className="badge bad">irreversível</span>}
                      {f.warnings.length > 0 && !f.irreversible && <span className="badge warn">aviso</span>}
                      {f.outdated && <span className="badge warn">check desatualizado</span>}
                    </span>
                  </span>
                </button>
              );
            })}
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
        <div className="stack" style={{ gap: 4 }}>
          <h2 style={{ margin: 0, fontSize: 17 }}>#{r.id} {r.title}</h2>
          <span className="muted small">
            {r.requester.github_login} · {r.mode === "guided" ? "guiado" : "SQL"} · commit <code>{m.commit_sha.slice(0, 7)}</code> · {r.scope}
          </span>
          {(f.irreversible || f.warnings.length > 0 || f.outdated) && (
            <span className="row" style={{ gap: 6, marginTop: 4 }}>
              {f.irreversible && <span className="badge bad">operação irreversível</span>}
              {f.warnings.length > 0 && <span className="badge warn">{f.warnings.length} aviso(s) de lint</span>}
              {f.outdated && <span className="badge warn">check desatualizado</span>}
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
