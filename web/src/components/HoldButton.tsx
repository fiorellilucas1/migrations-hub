import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

/** Escala da duração. Os testes baixam para não esperar segundos de verdade (test/setup.ts). */
export const holdConfig = { scale: 1 };

const TICK_MS = 16;
const RING = 2 * Math.PI * 11; // circunferência do anel (r = 11)
const SHAKE_MS = 420;
const DONE_MS = 1400;

/** Começa devagar, acelera no meio e assenta no fim: a faixa parece ter peso. */
const ease = (x: number) => (x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2);

/**
 * Botão de confirmar segurando: só chama `onConfirm` depois de ficar pressionado por `seconds`
 * (mouse, toque, ou Espaço/Enter). Soltar ou sair do botão antes zera: a faixa escoa de volta e o
 * botão dá uma tremida curta. Enquanto segura, um anel em volta da contagem se fecha; ao completar,
 * o botão fica verde com um check por um instante.
 */
export function HoldButton({ label, onConfirm, seconds = 2, tone = "primary", disabled = false }: {
  label: string;
  onConfirm: () => void;
  seconds?: number;
  tone?: "primary" | "danger";
  disabled?: boolean;
}) {
  const [progress, setProgress] = useState(0);
  const [holding, setHolding] = useState(false);
  const [shake, setShake] = useState(false);
  const [done, setDone] = useState(false);
  const timer = useRef<number | null>(null);
  const after = useRef<number | null>(null);
  const last = useRef(0);
  const confirm = useRef(onConfirm);
  confirm.current = onConfirm;

  const stop = () => {
    if (timer.current !== null) window.clearInterval(timer.current);
    timer.current = null;
  };
  const clearAfter = () => {
    if (after.current !== null) window.clearTimeout(after.current);
    after.current = null;
  };
  useEffect(() => () => { stop(); clearAfter(); }, []);
  useEffect(() => {
    if (disabled) { stop(); clearAfter(); setProgress(0); setHolding(false); setShake(false); setDone(false); }
  }, [disabled]);

  function start() {
    if (disabled || timer.current !== null) return;
    clearAfter();
    setShake(false);
    setDone(false);
    setHolding(true);
    last.current = 0;
    const ms = seconds * 1000 * holdConfig.scale;
    const t0 = Date.now();
    timer.current = window.setInterval(() => {
      const p = Math.min(1, (Date.now() - t0) / ms);
      last.current = p;
      setProgress(p);
      if (p >= 1) {
        stop();
        setHolding(false);
        setProgress(0);
        setDone(true);
        after.current = window.setTimeout(() => { after.current = null; setDone(false); }, DONE_MS);
        confirm.current();
      }
    }, TICK_MS);
  }
  function cancel() {
    if (timer.current === null) return;
    stop();
    setHolding(false);
    setProgress(0);
    if (last.current > 0.04) {      // um clique rápido não treme; desistir no meio, sim
      setShake(true);
      after.current = window.setTimeout(() => { after.current = null; setShake(false); }, SHAKE_MS);
    }
  }

  const onPointerDown = (e: PointerEvent) => { if (!(e.button > 0)) start(); };
  const onKeyDown = (e: KeyboardEvent) => {
    if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); start(); }
  };
  const onKeyUp = (e: KeyboardEvent) => { if (e.key === " " || e.key === "Enter") cancel(); };
  const left = Math.max(1, Math.ceil(seconds * (1 - progress)));
  const ring = done ? 1 : progress;
  const cls = ["hold", tone === "danger" && "danger", holding && "holding", shake && "shake", done && "done"]
    .filter(Boolean).join(" ");

  return (
    <button type="button" className={cls} disabled={disabled}
      aria-label={label} title={`Segure por ${seconds} s para confirmar`}
      onPointerDown={onPointerDown} onPointerUp={cancel} onPointerLeave={cancel} onPointerCancel={cancel}
      onKeyDown={onKeyDown} onKeyUp={onKeyUp} onBlur={cancel} onContextMenu={(e) => e.preventDefault()}>
      <span className="fill" style={{ width: `${(done ? 1 : ease(progress)) * 100}%` }} aria-hidden="true" />
      <span className="content" aria-hidden="true">
        {!disabled && (
          <span className="ring">
            <svg width="28" height="28" viewBox="0 0 28 28">
              <circle className="track" cx="14" cy="14" r="11" />
              <circle className="arc" cx="14" cy="14" r="11" strokeDasharray={RING} strokeDashoffset={RING * (1 - ring)} />
            </svg>
            {done
              ? <svg className="tick" width="14" height="14" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg>
              : <span className="num">{left}</span>}
          </span>
        )}
        <span>{label}</span>
      </span>
    </button>
  );
}
