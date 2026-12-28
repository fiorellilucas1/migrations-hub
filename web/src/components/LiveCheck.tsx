import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import type { CheckRun, CheckStep } from "../types";
import { isLive, lintCount, resultOf, stepTone } from "./CheckRunView";
import { Icon } from "./Icon";

/** Os passos do checker, na ordem em que rodam (app/checker/run.py). */
export const STEPS = ["preparar", "dry-run", "lint", "aplicar", "desfazer", "reaplicar"];

const HOLD_MS = 900;   // o resultado parado na tela, para dar tempo de ler
const ENTER_MS = 450;
const LAND_MS = 550;   // a descida até a barra
const TITLE: Record<CheckRun["status"], string> = {
  running: "Check rodando", queued: "Check na fila", succeeded: "Check passou", failed: "Check reprovado", error: "Erro no check",
};

/**
 * O check rodando, passo a passo. Abre empurrando o que está embaixo quando o check começa com a tela aberta. Quando ele termina, mostra o resultado por um instante e desce até a barra "Passos e
 * log", que é quem conta dali em diante. Só quem foi visto rodando faz isso: abrir um check já terminado não mostra nada.
 */
export function LiveCheck({ run, runs }: { run: CheckRun | null; runs: CheckRun[] }) {
  // `live`: o último check visto rodando. `on`: o check escolhido quando ele terminou; escolher outro encerra a saída.
  const [seen, setSeen] = useState<{ live: number; on: number | null } | null>(null);
  const ended = seen ? runs.find((r) => r.id === seen.live) : undefined;
  if (run && isLive(run)) {
    if (seen?.live !== run.id || seen.on !== null) setSeen({ live: run.id, on: null });
  } else if (seen) {
    if (!run || !ended || isLive(ended) || (seen.on !== null && seen.on !== run.id)) setSeen(null);
    else if (seen.on === null) setSeen({ live: seen.live, on: run.id });
  }
  const leaving = !isLive(run) && !!ended && !isLive(ended);
  const shown = isLive(run) ? run : leaving ? ended : null;

  const slot = useRef<HTMLDivElement>(null);
  // Só abre animado se apareceu com a tela já aberta; entrar na página com o check rodando o mostra direto.
  const visible = !!shown;
  const wasVisible = useRef(visible);
  useLayoutEffect(() => {
    if (visible && !wasVisible.current) open(slot.current);
    wasVisible.current = visible;
  }, [visible]);
  useEffect(() => {
    if (!leaving) return;
    let stop = () => {};
    const t = setTimeout(() => { stop = land(slot.current, () => setSeen(null)); }, HOLD_MS);
    return () => { clearTimeout(t); stop(); };
  }, [leaving]);

  if (!shown) return null;
  return <div className="live-slot" ref={slot}><Panel run={shown} /></div>;
}

function Panel({ run }: { run: CheckRun }) {
  const running = run.status === "running";
  const done: Pick<CheckStep, "name" | "status" | "seconds">[] = (isLive(run) ? run.progress : resultOf(run).steps) ?? [];
  const n = lintCount(run);
  return (
    <section className={`panel live-check ${run.status}`} aria-label="Check ao vivo">
      <div className="row spread">
        <strong>{TITLE[run.status]}</strong>
        <span className="muted small" role="status">{run.status === "queued" ? "o checker já vai pegar" : `${done.length} de ${STEPS.length} passos`}</span>
      </div>
      <div className="track"><div style={{ transform: `scaleX(${done.length / STEPS.length})` }} /></div>
      <ol>
        {STEPS.map((name, i) => {
          const s = done.find((x) => x.name === name);
          const now = running && !s && i === done.length;
          const warn = !!s && stepTone(s, run) === "warn";
          return (
            <li key={name} className={s ? `${s.status}${warn ? " warn" : ""}` : now ? "now" : ""}>
              {warn ? <span className="live-mark" aria-hidden="true">!</span>
                : s?.status === "passed" ? <Icon name="check" size={16} className="drawn" /> : s?.status === "failed" ? <Icon name="cross" size={16} className="drawn" />
                : now ? <span className="spinner" aria-hidden="true" /> : <span className="todo" aria-hidden="true" />}
              <span>{name}</span>
              <span className="muted small">{s && name === "lint" && n > 0 && <span className={warn ? "warn-text" : "bad-text"}>{n === 1 ? "1 achado" : `${n} achados`} · </span>}
                {s ? (s.status === "skipped" ? "pulado" : `${s.seconds.toFixed(1)} s`) : ""}</span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

const canAnimate = (el: HTMLElement) =>
  !!el.animate && !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
/** O vão da grade e quem vem depois do painel: o vão não anima com a altura, então eles andam esse pedaço. */
function below(slot: HTMLElement) {
  const siblings = [...slot.parentElement!.children];
  return { gap: parseFloat(getComputedStyle(slot.parentElement!).rowGap) || 0, rest: siblings.slice(siblings.indexOf(slot) + 1) };
}

/** Abre o painel de cima para baixo, enquanto o que está embaixo desce para dar lugar. */
function open(slot: HTMLElement | null) {
  const panel = slot?.firstElementChild;
  if (!slot || !panel || !canAnimate(slot)) return;
  const { gap, rest } = below(slot);
  const { height } = slot.getBoundingClientRect();
  const timing = { duration: ENTER_MS, easing: "cubic-bezier(.2, .7, .2, 1)" };
  slot.animate([{ height: "0px" }, { height: `${height}px` }], timing);
  rest.forEach((el) => el.animate([{ transform: `translateY(${-gap}px)` }, { transform: "none" }], timing));
  // O corte acompanha a altura; as folgas de 40px são para não cortar a sombra.
  panel.animate([
    { clipPath: `inset(-40px -40px ${height}px)`, opacity: 0 },
    { clipPath: "inset(-40px -40px -40px)", opacity: 1 },
  ], timing);
}

/**
 * Leva o painel até a barra "Passos e log" enquanto o que está embaixo sobe para o lugar dele. Devolve como cancelar.
 * Sem animação (movimento reduzido ou navegador sem suporte), só termina.
 */
function land(slot: HTMLElement | null, done: () => void): () => void {
  const panel = slot?.firstElementChild as HTMLElement | null | undefined;
  const bar = slot?.parentElement?.querySelector<HTMLElement>(".steps-panel");
  if (!slot || !panel || !bar || !canAnimate(slot)) {
    done();
    return () => {};
  }
  const { gap, rest } = below(slot);
  const { top, height } = panel.getBoundingClientRect();
  const to = bar.getBoundingClientRect();
  const dy = to.top - (height + gap) - top;   // a barra também sobe quando o painel sai
  const barHeight = bar.querySelector("summary")!.getBoundingClientRect().height + 36;
  const timing = { duration: LAND_MS, easing: "cubic-bezier(.5, 0, .2, 1)", fill: "forwards" as const };

  // Fora do fluxo, o painel desce inteiro por cima do SQL enquanto o lugar dele fecha.
  Object.assign(panel.style, { position: "absolute", top: "0", left: "0", right: "0", overflow: "hidden" });
  const anims = [
    slot.animate([{ height: `${height}px` }, { height: "0px" }], timing),
    ...rest.map((el) => el.animate([{ transform: "none" }, { transform: `translateY(${-gap}px)` }], timing)),
    panel.animate([
      { transform: "none", height: `${height}px`, opacity: 1 },
      { opacity: 1, offset: 0.65 },
      { transform: `translateY(${dy}px)`, height: `${barHeight}px`, opacity: 0 },
    ], timing),
  ];
  const release = () => {
    anims.forEach((a) => a.cancel());
    panel.removeAttribute("style");
  };
  anims[0].onfinish = () => {
    flushSync(done);   // tira o painel antes de soltar o resto, senão o vão volta por um quadro
    release();
    bar.animate([{ borderColor: "var(--accent)", boxShadow: "0 0 0 3px var(--accent-soft)" }, {}], { duration: 700, easing: "ease-out" });
  };
  return release;
}
