import { useEffect } from "react";

// Um só por vez: a Gestão mostra uma aba de cada vez.
let dirty = false;

/** Marca que a tela tem mudança não salva: fechar ou recarregar a página pede confirmação. */
export function useUnsaved(isDirty: boolean) {
  useEffect(() => {
    dirty = isDirty;
    if (!isDirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => { dirty = false; window.removeEventListener("beforeunload", warn); };
  }, [isDirty]);
}

/** Pode sair da tela? Com mudança não salva, pergunta antes. */
export const confirmLeave = () => !dirty || window.confirm("Há alterações não salvas. Sair e descartar?");
