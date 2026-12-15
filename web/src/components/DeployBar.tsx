import { useState } from "react";
import { api } from "../api";
import { releaseName } from "../release";
import type { DeployProgress } from "../types";
import { Icon } from "./Icon";

/** Com mais versões que isso, a barra vira uma só: os pedaços ficariam pequenos demais para ler. */
const MAX_PARTS = 8;

/** O andamento do deploy (ou rollback) do banco: um pedaço por versão, do tamanho das requisições dela. */
export function DeployBar({ progress: p }: { progress: DeployProgress }) {
  const [log, setLog] = useState<{ id: number; text: string } | null>(null);
  const rollback = p.kind === "rollback";
  const failed = p.status === "failed";
  const now = p.current;
  const nameOf = (r: { release_id: number | null; release_label: string | null }) => releaseName(r.release_label, null, r.release_id);
  const title = p.status === "queued" ? (rollback ? "Rollback na fila" : "Deploy na fila")
    : p.status === "succeeded" ? (rollback ? "Rollback concluído" : "Deploy concluído")
    : now ? `${failed ? "Parou" : rollback ? "Desfazendo" : "Aplicando"} ${failed ? "na" : "a"} ${nameOf(now)}` : "Deploy parou";
  const left = p.total - p.done - 1;
  const parts = p.releases.length > MAX_PARTS ? [{ release_id: null, release_label: null, total: p.total, done: p.done }] : p.releases;

  async function showLog(id: number) {
    if (log) { setLog(null); return; }
    try { setLog({ id, text: (await api.getDeployment(id)).log ?? "Sem log ainda." }); }
    catch (e) { setLog({ id, text: `Não deu para abrir o log: ${(e as Error).message}` }); }
  }

  return (
    <div className={`deploy-bar ${p.status}`}>
      <div className="deploy-bar-head">
        {p.status === "running" ? <span className="spinner" aria-hidden="true" />
          : p.status === "succeeded" ? <Icon name="check" size={16} className="drawn" />
          : failed ? <Icon name="cross" size={16} className="drawn" /> : <span className="todo" aria-hidden="true" />}
        <strong role="status">{title}</strong>
        <span className="deploy-bar-count"><strong>{p.done}</strong> de {p.total} {p.total === 1 ? "requisição" : "requisições"}</span>
      </div>
      <div className="deploy-bar-parts" role="progressbar" aria-label={rollback ? "Andamento do rollback" : "Andamento do deploy"}
        aria-valuemin={0} aria-valuemax={p.total} aria-valuenow={p.done}>
        {parts.map((r) => {
          const here = p.releases === parts ? now?.release_id === r.release_id && !!now : !!now;
          const state = r.done === r.total ? "done" : here ? (failed ? "bad" : "now") : "";
          return (
            <div key={r.release_id ?? "sem"} className={state} style={{ flexGrow: r.total }}>
              <div className="track"><div style={{ transform: `scaleX(${r.done / r.total})` }} /></div>
              {p.releases === parts && <span className="mono">{nameOf(r)}</span>}
            </div>
          );
        })}
      </div>
      {now && (
        <div className="deploy-bar-foot small">
          {failed ? <span>A #{now.request_id} falhou.{left > 0 && (left === 1 ? " A seguinte não rodou." : ` As ${left} seguintes não rodaram.`)}</span>
            : <span className="muted clamp" title={now.title}>#{now.request_id} {now.title}</span>}
          {failed && <button type="button" aria-expanded={!!log} onClick={() => showLog(now.deployment_id)}>{log ? "Fechar o log" : "Ver o log"}</button>}
        </div>
      )}
      {failed && log && log.id === now?.deployment_id && <pre>{log.text}</pre>}
    </div>
  );
}
