import { useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";
import { KINDS, type Kind } from "./model";

/** Esconde do diagrama inteiro (mapa, cartões, listas e busca) as tabelas de um tipo. O tipo que o escopo não tem fica desligado. */
export function Filters({ kinds, hidden, change }: { kinds: Map<Kind, Set<string>>; hidden: Kind[]; change: (hidden: Kind[]) => void }) {
  const [open, setOpen] = useState(false), box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", out);
    return () => document.removeEventListener("pointerdown", out);
  }, [open]);
  return (
    <div className="dg-filters" ref={box} onKeyDown={(e) => { if (e.key === "Escape" && open) { setOpen(false); box.current!.querySelector("button")!.focus(); } }}>
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>Esconder tabelas{!!hidden.length && <span className="dg-badge">{hidden.length}</span>}<Icon name="down" size={14} /></button>
      {open && (
        <div className="dg-pop" role="group" aria-label="Esconder tabelas">
          {KINDS.map(({ kind, label, help }) => (
            <label key={kind}>
              <input type="checkbox" disabled={!kinds.get(kind)!.size} checked={hidden.includes(kind)} onChange={(e) => change(e.target.checked ? [...hidden, kind] : hidden.filter((k) => k !== kind))} />
              <span>{label}<span className="muted small">{help}</span></span>
              <span className="muted">{kinds.get(kind)!.size.toLocaleString("pt-BR")}</span>
            </label>
          ))}
          <p className="muted small">O tipo sai do nome da tabela.</p>
          {!!hidden.length && <button type="button" className="linklike small" onClick={() => change([])}>Mostrar todas</button>}
        </div>
      )}
    </div>
  );
}
