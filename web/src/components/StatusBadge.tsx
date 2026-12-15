const KIND: Record<string, string> = {
  awaiting_publish: "run", awaiting_checks: "run", checking: "run", queued: "run", running: "run",
  awaiting_dba: "warn",
  approved: "ok", succeeded: "ok", passed: "ok", merged: "run",
  generation_failed: "bad", rejected: "bad", failed: "bad", error: "bad",
  skipped: "", canceled: "",
};

const LABEL: Record<string, string> = {
  awaiting_publish: "aguardando publicação", awaiting_checks: "aguardando checks", checking: "rodando checks",
  awaiting_dba: "aguardando DBA", approved: "aprovada",
  rejected: "reprovada", generation_failed: "falha na geração", merged: "mergeada",
  queued: "na fila", running: "rodando", succeeded: "passou", failed: "falhou", error: "erro do hub",
  passed: "passou", skipped: "pulado", canceled: "cancelado",
};

/** Só pulsa o que está mesmo andando agora; na fila fica parado. */
const LIVE = new Set(["checking", "running", "awaiting_publish"]);

export function StatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <span className="badge">—</span>;
  return <span className={`badge status ${KIND[status] ?? ""}${LIVE.has(status) ? " live" : ""}`} title={status}>{LABEL[status] ?? status}</span>;
}

export const STATUS_OPTIONS = ["awaiting_publish", "generation_failed", "awaiting_checks", "checking", "awaiting_dba", "rejected", "approved", "merged"];
export const statusLabel = (s: string) => LABEL[s] ?? s;
