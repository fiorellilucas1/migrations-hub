import { useState } from "react";

/** Os números a mostrar: todos até 7; depois, a primeira, a última e as vizinhas da atual (null = reticências). */
export function pageNumbers(page: number, pages: number): (number | null)[] {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i + 1);
  const from = Math.max(2, Math.min(page - 1, pages - 4)), to = Math.min(pages - 1, Math.max(page + 1, 5));
  const middle = Array.from({ length: to - from + 1 }, (_, i) => from + i);
  return [1, ...(from > 2 ? [null] : []), ...middle, ...(to < pages - 1 ? [null] : []), pages];
}

/** Paginação das listas: a faixa mostrada e as páginas, sempre numa linha. `compact`: setas no lugar das palavras. */
export function Pager({ page, perPage, total, onPage, compact = false }: {
  page: number; perPage: number; total: number; onPage: (page: number) => void; compact?: boolean;
}) {
  const pages = Math.max(1, Math.ceil(total / perPage));
  return (
    <div className={compact ? "queue-pager" : "pager"}>
      <span className="muted small">{total ? (page - 1) * perPage + 1 : 0}–{Math.min(total, page * perPage)} de {total}</span>
      <nav aria-label="Paginação" className="pager-pages">
        <button type="button" aria-label="Anterior" disabled={page <= 1} onClick={() => onPage(page - 1)}>{compact ? "‹" : "Anterior"}</button>
        {pageNumbers(page, pages).map((n, i) => (n === null
          ? <span key={`gap-${i}`} className="muted" aria-hidden="true">…</span>
          : <button key={n} type="button" className={n === page ? "current" : undefined}
              aria-current={n === page ? "page" : undefined} onClick={() => onPage(n)}>{n}</button>))}
        <button type="button" aria-label="Próxima" disabled={page >= pages} onClick={() => onPage(page + 1)}>{compact ? "›" : "Próxima"}</button>
      </nav>
    </div>
  );
}

/** Lista longa aberta aos poucos: os primeiros `step` itens e um botão para mais. */
export function useShowMore<T>(items: T[], step: number) {
  const [limit, setLimit] = useState(step);
  const hidden = Math.max(0, items.length - limit);
  return { shown: hidden ? items.slice(0, limit) : items, hidden, more: () => setLimit((n) => n + step) };
}

export function ShowMore({ hidden, step, what, onClick }: { hidden: number; step: number; what: string; onClick: () => void }) {
  if (!hidden) return null;
  return <button type="button" className="show-more" onClick={onClick}>Mostrar mais {Math.min(step, hidden)} de {hidden} {what}</button>;
}
