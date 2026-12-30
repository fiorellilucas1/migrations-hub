import type { MouseEvent, ReactNode } from "react";
import { Link } from "react-router-dom";
import { Icon } from "../components/Icon";
import { byDegree, plural, shortType, twoAway, type Model, type Relation } from "./model";
import type { View } from "./stage";

const Section = ({ title, children }: { title: string; children: ReactNode }) => <section><h3>{title}</h3>{children}</section>;
/** Uma lista de tabelas ou colunas: começa fechada, só com a contagem, porque passa fácil de 40. */
const Fold = ({ title, children }: { title: string; children: ReactNode }) => <details><summary><Icon name="right" size={14} />{title}</summary>{children}</details>;

function RelationText({ relation: r }: { relation: Relation }) {
  return <span className="muted"><span className="mono">{r.fromColumns.join(", ")} → {r.toColumns.join(", ")}</span>
    {r.oneToOne && " · 1:1"}</span>;
}

/** O painel ao lado do diagrama: a tabela em foco (ou clicada) ou a lista do que há na tela. */
export function Info({ model: m, view, table, schema, levels, path, pick }: {
  model: Model; view: View; table: string | null; schema: string | null; levels: number;
  path: (target?: string) => string;
  /** Clicaram numa tabela da lista. Devolve `true` se o próprio diagrama foi até ela (sem trocar de tela). */
  pick: (id: string) => boolean;
}) {
  const links = (id: string) => (m.degree(id) ? plural(m.degree(id), "vínculo", "vínculos") : "sem ligação");
  const click = (id: string) => (e: MouseEvent) => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey && pick(id)) e.preventDefault(); };
  const item = (id: string, extra: ReactNode, key = id) => (
    <Link key={key} className="dg-item" to={path(id)} onClick={click(id)} aria-current={view === "focus" && id === table ? "true" : undefined}>
      <span className="mono">{id}</span>{typeof extra === "string" ? <span className="muted">{extra}</span> : extra}
    </Link>
  );
  const items = (ids: string[]) => ids.map((id) => item(id, links(id)));
  const t = table ? m.tables.get(table) : null;

  if (t) {
    const out = m.out(t.id).filter((r) => r.to !== t.id), into = m.into(t.id).filter((r) => r.from !== t.id), self = m.out(t.id).filter((r) => r.to === t.id);
    const audit = m.audit.filter((r) => r.from === t.id || r.to === t.id).length, far = view === "focus" && levels === 2 ? twoAway(m, t.id) : null;
    return (
      <aside className="dg-info" aria-label="Detalhes">
        <h2 className="mono">{t.id}</h2>
        <p className="muted">{[plural(t.columns.length, "coluna", "colunas"), t.partitions && plural(t.partitions, "partição", "partições"), t.own && "só existe neste cliente"].filter(Boolean).join(" · ")}</p>
        {!!audit && <p className="muted">{plural(audit, "FK de auditoria fora do desenho", "FKs de auditoria fora do desenho")} (created_by, updated_by, deleted_by).</p>}
        {view !== "focus" && <div className="row">
          <Link className="button" to={path(t.id)}>Foco na tabela</Link>
        </div>}
        <Fold title={`Referencia (${out.length})`}>{out.map((r, i) => item(r.to, <RelationText relation={r} />, `${r.to}${i}`))}{!out.length && <p className="muted">Nenhuma FK de saída.</p>}</Fold>
        <Fold title={`É referenciada por (${into.length})`}>{into.map((r, i) => item(r.from, <RelationText relation={r} />, `${r.from}${i}`))}{!into.length && <p className="muted">Nenhuma tabela aponta para ela.</p>}</Fold>
        {!!self.length && <Section title="Aponta para ela mesma">{self.map((r) => <p key={r.column}><RelationText relation={r} /></p>)}</Section>}
        {far && <Fold title={`A 2 níveis, em qualquer sentido (${far.length})`}>{items(far)}{!far.length && <p className="muted">Nenhuma.</p>}</Fold>}
        <Fold title={`Colunas (${t.columns.length})`}>
          {t.columns.map((c) => <div key={c.name} className="dg-item mono"><span className={c.pk ? "strong" : undefined}>{c.name}</span>
            <span className="muted">{[c.pk && "PK", c.fk && "FK", c.unique && "UK", shortType(c.type), !c.nullable && "not null"].filter(Boolean).join(" ")}</span></div>)}
        </Fold>
      </aside>
    );
  }
  if (view === "map" && schema) {
    const all = [...(m.bySchema.get(schema) ?? [])].sort(byDegree(m)), linked = all.filter((id) => m.degree(id)), loose = all.filter((id) => !m.degree(id));
    return (
      <aside className="dg-info" aria-label="Detalhes">
        <h2 className="mono">{schema}</h2><p className="muted">{plural(all.length, "tabela", "tabelas")}</p>
        <Fold title={`Tabelas ligadas (${linked.length})`}>{items(linked)}</Fold>
        {!!loose.length && <Fold title={`Tabelas sem ligação (${loose.length})`}>{items(loose)}</Fold>}
      </aside>
    );
  }
  return null;
}
