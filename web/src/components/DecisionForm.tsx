import { useState, type FormEvent } from "react";
import { api } from "../api";
import { useSession } from "../session";
import type { LintFinding } from "../types";

/** Aprovar ou reprovar um commit. A API é quem decide se pode (can_approve, quatro olhos, irreversível). */
export function DecisionForm({ migrationId, warnings, onDone }: {
  migrationId: number;
  warnings: LintFinding[];
  onDone: () => void;
}) {
  const { me } = useSession();
  const [reason, setReason] = useState("");
  const [ack, setAck] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const irreversible = warnings.filter((w) => w.rule === "irreversible");

  async function decide(decision: "approved" | "rejected", e?: FormEvent) {
    e?.preventDefault();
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
  return (
    <form className="stack" onSubmit={(e) => decide("approved", e)}>
      <label>
        Motivo (obrigatório)
        <textarea aria-label="Motivo da decisão" value={reason} onChange={(e) => setReason(e.target.value)}
          style={{ minHeight: 60, fontFamily: "inherit" }} />
      </label>
      {irreversible.length > 0 && (
        <label className="inline">
          <input type="checkbox" checked={ack} onChange={(e) => setAck(e.target.checked)} />
          Confirmo que a migration tem operação irreversível ({irreversible.map((w) => w.statement).join("; ")})
        </label>
      )}
      {error && <div className="alert bad" role="alert">{error}</div>}
      <div className="row">
        <button className="primary" type="submit" disabled={busy || !reason.trim()}>Aprovar</button>
        <button className="danger" type="button" disabled={busy || !reason.trim()} onClick={() => decide("rejected")}>Reprovar</button>
      </div>
    </form>
  );
}
