import { useState } from "react";
import { api } from "../api";
import { useSession } from "../session";
import type { LintFinding } from "../types";
import { HoldButton } from "./HoldButton";

/**
 * Aprovar (segurando o botão) ou reprovar um commit. A API é quem decide se pode
 * (can_approve, quatro olhos, irreversível). Com operação irreversível, o botão fica vermelho,
 * pede mais tempo e só libera depois da confirmação.
 */
export function DecisionForm({ migrationId, warnings, onDone, ownRequest = false, outdated = false }: {
  migrationId: number;
  warnings: LintFinding[];
  onDone: () => void;
  /** Quem decide é quem pediu: aprovar fica travado (quatro olhos); reprovar continua, para desistir. */
  ownRequest?: boolean;
  /** O check rodou sobre outra base (a main ou a versão mudou): aprovar espera o novo teste. */
  outdated?: boolean;
}) {
  const { me } = useSession();
  const [reason, setReason] = useState("");
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const irreversible = warnings.filter((w) => w.rule === "irreversible");

  async function decide(decision: "approved" | "rejected") {
    setBusy(true);
    setError(null);
    try {
      await api.decide(migrationId, { decision, reason, acknowledge_irreversible: ack });
      setReason("");
      onDone();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!me?.can_approve) {
    return <p className="muted small">Só um DBA com permissão de aprovar pode decidir.</p>;
  }
  const noReason = !reason.trim();
  return (
    <div className="stack" style={{ gap: 10 }}>
      {irreversible.length > 0 && (
        <label className="ack">
          <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
          <span>
            Entendo que esta migration tem operação irreversível e os dados apagados não voltam no rollback.
            {irreversible.map((w, i) => <code key={i}>{w.statement}</code>)}
          </span>
        </label>
      )}
      <label>
        Motivo (obrigatório)
        <textarea aria-label="Motivo da decisão" value={reason} onChange={(e) => setReason(e.target.value)}
          style={{ minHeight: 70, fontFamily: "inherit" }} />
      </label>
      {error && <div className="alert bad" role="alert">{error}</div>}
      <HoldButton label="Segure para aprovar" tone={irreversible.length ? "danger" : "primary"}
        seconds={irreversible.length ? 3 : 2} disabled={ownRequest || outdated || busy || noReason || (irreversible.length > 0 && !ack)}
        onConfirm={() => decide("approved")} />
      {ownRequest
        ? <span className="muted small">Você não pode aprovar sua própria requisição. Peça a outro DBA. Reprovar continua liberado, para desistir e corrigir.</span>
        : outdated ? <span className="muted small">Para aprovar, rode os checks de novo: a main ou a versão da demanda mudou depois deles.</span>
        : irreversible.length > 0 && !ack && <span className="muted small">Marque a confirmação acima para liberar.</span>}
      <button className="danger block" type="button" disabled={busy || noReason} onClick={() => decide("rejected")}>Reprovar</button>
    </div>
  );
}
