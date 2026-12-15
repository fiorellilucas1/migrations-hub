import { useEffect } from "react";

const APP = "Hub de migrations";

/** O título da aba do navegador: com várias abas do hub abertas, dá para saber qual é qual. */
export function usePageTitle(title: string | null | undefined) {
  useEffect(() => {
    document.title = title ? `${title} · ${APP}` : APP;
    return () => { document.title = APP; };
  }, [title]);
}
