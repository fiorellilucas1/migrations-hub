import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";

/** Escala da duração. Os testes baixam para não esperar segundos de verdade (test/setup.ts). */
export const holdConfig = { scale: 1 };

const TICK_MS = 30;

/**
 * Botão de confirmar segurando: só chama `onConfirm` depois de ficar pressionado por `seconds`
 * (mouse, toque, ou Espaço/Enter). Soltar ou sair do botão antes zera.
 */
export function HoldButton({ label, onConfirm, seconds = 2, tone = "primary", disabled = false }: {
  label: string;
  onConfirm: () => void;
  seconds?: number;
  tone?: "primary" | "danger";
  disabled?: boolean;
}) {
  const [progress, setProgress] = useState(0);
  const timer = useRef<number | null>(null);
  const confirm = useRef(onConfirm);
  confirm.current = onConfirm;

  const stop = () => {
    if (timer.current !== null) window.clearInterval(timer.current);
    timer.current = null;
  };
  useEffect(() => stop, []);
  useEffect(() => { if (disabled) { stop(); setProgress(0); } }, [disabled]);

  function start() {
    if (disabled || timer.current !== null) return;
    const ms = seconds * 1000 * holdConfig.scale;
    const t0 = Date.now();
    timer.current = window.setInterval(() => {
      const p = Math.min(1, (Date.now() - t0) / ms);
      setProgress(p);
      if (p >= 1) {
        stop();
        setProgress(0);
        confirm.current();
      }
    }, TICK_MS);
  }
  function cancel() {
    if (timer.current === null) return;
    stop();
    setProgress(0);
  }

  const onPointerDown = (e: PointerEvent) => { if (!(e.button > 0)) start(); };
  const onKeyDown = (e: KeyboardEvent) => {
    if ((e.key === " " || e.key === "Enter") && !e.repeat) { e.preventDefault(); start(); }
  };
  const onKeyUp = (e: KeyboardEvent) => { if (e.key === " " || e.key === "Enter") cancel(); };
  const left = Math.ceil(seconds * (1 - progress));

  return (
    <button type="button" className={`hold ${tone === "danger" ? "danger" : ""}`} disabled={disabled}
      aria-label={label} title={`Segure por ${seconds} s para confirmar`}
      onPointerDown={onPointerDown} onPointerUp={cancel} onPointerLeave={cancel} onPointerCancel={cancel}
      onKeyDown={onKeyDown} onKeyUp={onKeyUp} onBlur={cancel} onContextMenu={(e) => e.preventDefault()}>
      <span className="fill" style={{ width: `${progress * 100}%` }} aria-hidden="true" />
      <span className="content" aria-hidden="true">
        <span>{label}</span>
        <span className="count">{disabled ? "" : `${progress > 0 ? left : seconds} s`}</span>
      </span>
    </button>
  );
}
