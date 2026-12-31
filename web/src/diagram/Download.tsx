import { useEffect, useRef, useState } from "react";
import { Icon } from "../components/Icon";

/** O ícone de download: abre as opções ao passar o mouse, no clique (toque) e pelo teclado. */
export function Download({ save }: { save: (kind: "svg" | "png") => void }) {
  const [open, setOpen] = useState(false), box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", out);
    return () => document.removeEventListener("pointerdown", out);
  }, [open]);
  const pick = (kind: "svg" | "png") => { setOpen(false); save(kind); };
  return (
    <div className="dg-download" ref={box} onPointerEnter={(e) => e.pointerType === "mouse" && setOpen(true)} onPointerLeave={(e) => e.pointerType === "mouse" && setOpen(false)}
      onBlur={(e) => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }}
      onKeyDown={(e) => { if (e.key === "Escape" && open) { setOpen(false); box.current!.querySelector("button")!.focus(); } }}>
      {/* Com o mouse, a lista já abriu ao chegar no ícone: o clique não pode fechar. */}
      <button type="button" className="dg-icon" aria-label="Baixar esta vista" aria-expanded={open} onClick={() => setOpen(true)}><Icon name="download" /></button>
      {open && (
        <div className="dg-options"><div role="group" aria-label="Formato do arquivo">
          <button type="button" onClick={() => pick("png")}>PNG<span className="muted small">imagem</span></button>
          <button type="button" onClick={() => pick("svg")}>SVG<span className="muted small">amplia sem perder nitidez</span></button>
        </div></div>
      )}
    </div>
  );
}
