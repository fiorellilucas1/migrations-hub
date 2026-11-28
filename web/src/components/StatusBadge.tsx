const KIND: Record<string, string> = {
  generating: "run", checking: "run", queued: "run", running: "run",
  awaiting_dba: "warn",
  approved: "ok", succeeded: "ok", passed: "ok", merged: "ok",
  generation_failed: "bad", rejected: "bad", failed: "bad", error: "bad",
  skipped: "",
};

const LABEL: Record<string, string> = {
  generating: "gerando", checking: "em checks", awaiting_dba: "aguardando DBA", approved: "aprovada",
  rejected: "reprovada", generation_failed: "falha na geração", merged: "mergeada",
  queued: "na fila", running: "rodando", succeeded: "passou", failed: "falhou", error: "erro do hub",
  passed: "passou", skipped: "pulado",
};

export function StatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) return <span className="badge">—</span>;
  return <span className={`badge ${KIND[status] ?? ""}`} title={status}>{LABEL[status] ?? status}</span>;
}

export const STATUS_OPTIONS = ["generating", "generation_failed", "checking", "awaiting_dba", "rejected", "approved", "merged"];
export const statusLabel = (s: string) => LABEL[s] ?? s;
