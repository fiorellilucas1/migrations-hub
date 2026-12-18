import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import { Icon } from "./Icon";

/** Acima disto, os botões viram um menu: com dezenas de clientes, a faixa tomava a tela. */
const MAX_PILLS = 7;
/** Acima disto, o menu ganha a busca. */
const SEARCH_FROM = 8;

/** Escolher um entre poucos (botões lado a lado) ou entre muitos (menu). `list`: sempre menu (o cliente, que cresce). */
export function ChoicePills({ label, options, value, onPick, list = false, nameOf, hideLabel = false }: {
  label: string; options: string[]; value: string; onPick: (value: string) => void; list?: boolean;
  /** O texto de cada opção, quando não é o próprio valor (status: "awaiting_dba" → "aguardando DBA"). */
  nameOf?: (value: string) => string;
  /** O rótulo só para leitor de tela: numa barra de filtros, ao lado dos outros, sem ocupar uma linha. */
  hideLabel?: boolean;
}) {
  if (list || options.length > MAX_PILLS) return <Picker label={label} options={options} value={value} onPick={onPick} nameOf={nameOf ?? ((o) => o)} hideLabel={hideLabel} />;
  return (
    <div className="pills" role="group" aria-label={label}>
      {options.map((o) => <button key={o} type="button" aria-pressed={o === value} onClick={() => onPick(o)}>{o}</button>)}
    </div>
  );
}

/** Menu de escolha no visual do hub: abre embaixo, marca a escolhida, busca quando há muitas e anda pelas setas. */
function Picker({ label, options, value, onPick, nameOf, hideLabel }: {
  label: string; options: string[]; value: string; onPick: (value: string) => void; nameOf: (value: string) => string; hideLabel: boolean;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const shown = options.filter((o) => nameOf(o).toLowerCase().includes(q.trim().toLowerCase()));

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  useEffect(() => { if (open) setActive(Math.max(0, shown.indexOf(value))); }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { (box.current?.querySelector(`[data-i="${active}"]`) as HTMLElement | null)?.scrollIntoView?.({ block: "nearest" }); }, [active, open]);

  function close() { setOpen(false); setQ(""); button.current?.focus(); }
  function pick(o: string) { onPick(o); close(); }
  function keys(e: KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); close(); }
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) { setOpen(true); return; }
      setActive((i) => (i + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % Math.max(1, shown.length));
    } else if (e.key === "Enter" && open && shown[active]) { e.preventDefault(); pick(shown[active]); }
  }

  return (
    <div className="picker" ref={box} onKeyDown={keys}>
      <span id={`${id}-l`} className={hideLabel ? "sr-only" : undefined}>{label}</span>
      <button ref={button} type="button" role="combobox" aria-labelledby={`${id}-l`} aria-haspopup="listbox" aria-expanded={open}
        aria-controls={`${id}-list`} aria-activedescendant={open && shown[active] ? `${id}-${active}` : undefined}
        onClick={() => (open ? close() : setOpen(true))}>
        <span>{nameOf(value)}</span><Icon name="down" size={16} className={open ? "flip" : undefined} />
      </button>
      {open && (
        <div className="picker-pop">
          {options.length >= SEARCH_FROM && <input type="search" autoFocus aria-label={`Buscar ${label.toLowerCase()}`}
            placeholder="Buscar" value={q} onChange={(e) => { setQ(e.target.value); setActive(0); }} />}
          <div id={`${id}-list`} role="listbox" aria-labelledby={`${id}-l`}>
            {shown.map((o, i) => (
              <button key={o} id={`${id}-${i}`} data-i={i} type="button" role="option" aria-selected={o === value} tabIndex={-1}
                className={i === active ? "active" : undefined} onMouseEnter={() => setActive(i)} onClick={() => pick(o)}>
                <span>{nameOf(o)}</span>{o === value && <Icon name="check" size={16} />}
              </button>
            ))}
            {!shown.length && <span className="muted small picker-empty">Nada encontrado.</span>}
          </div>
        </div>
      )}
    </div>
  );
}
