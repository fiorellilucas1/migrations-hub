import { useState } from "react";
import { how, stateOf, type State } from "../standards";
import type { StandardsReview } from "../types";

const MARK: Record<State, { mark: string; word: string }> = {
  error: { mark: "✗", word: "Erro" }, warning: { mark: "!", word: "Aviso" }, ok: { mark: "✓", word: "Ok" },
  none: { mark: "·", word: "Não se aplica" },
};
const ORDER: State[] = ["error", "warning", "ok", "none"];

/** O que vai abaixo do nome: na regra montada na tela que acusou, o que falta em cada objeto; senão, como cumprir. */
function notes(rule: StandardsReview["rules"][number], review: StandardsReview): string[] {
  const found = [...new Set(review.findings.filter((f) => f.rule === rule.key).map((f) => f.message))];
  if (!found.length || (rule.pattern && !rule.hint)) return how(rule) ? [how(rule)] : [];
  return found.length > 3 ? [...found.slice(0, 3), `e mais ${found.length - 3}`] : found;
}

/** Modo SQL: as regras do time que valem para o que está escrito, com o estado de cada uma. */
export function StandardsPanel({ review }: { review: StandardsReview }) {
  const [all, setAll] = useState(false);
  const rows = review.rules.map((rule) => ({ rule, state: stateOf(rule, review) }))
    .filter((r) => all || r.state !== "none").sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state));
  return (
    <section className="panel std-panel" aria-label="Padrões do time">
      <div className="row spread">
        <span className="eyebrow">Padrões do time</span>
        <button type="button" aria-pressed={all} onClick={() => setAll(!all)}>{all ? "Só os deste SQL" : "Ver todos"}</button>
      </div>
      {rows.map(({ rule, state }) => (
        <div key={rule.key} className="std-rule">
          <span className={`std-mark ${state}`} role="img" aria-label={MARK[state].word}>{MARK[state].mark}</span>
          <div>{rule.name}{notes(rule, review).map((n) => <small key={n} className="muted">{n}</small>)}</div>
        </div>
      ))}
      {!rows.length && <span className="muted small">As regras aparecem aqui conforme o que você escreve.</span>}
      <span className="muted small">O check também roda o Squawk, que não aparece aqui.</span>
    </section>
  );
}

/** Antes do botão de enviar, nos dois modos: só o que não aparece em cima. Os avisos e erros já estão na operação ou no painel. */
export function StandardsSummary({ review, later = 0 }: { review: StandardsReview; later?: number }) {
  if (review.error) return <div className="alert warn small" role="status">Não deu para conferir os padrões do time: {review.error}</div>;
  const ok = !review.findings.length && review.rules.some((r) => r.checked);
  return (
    <>
      {ok && <div className="alert ok small" role="status">Dentro dos padrões do time.</div>}
      {later > 0 && <span className="muted small">{later === 1 ? "1 regra só é conferida" : `${later} regras só são conferidas`} no check.</span>}
    </>
  );
}
