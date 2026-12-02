/** Tema do hub: segue o sistema por padrão; a escolha fica no navegador (localStorage). */
export type ThemeChoice = "system" | "light" | "dark";

const KEY = "hub-theme";

export function readTheme(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

/** Aplica no <html>: data-theme="light"|"dark" força; sem o atributo, vale o prefers-color-scheme do CSS. */
export function applyTheme(choice: ThemeChoice) {
  const root = document.documentElement;
  if (choice === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", choice);
  try {
    if (choice === "system") localStorage.removeItem(KEY);
    else localStorage.setItem(KEY, choice);
  } catch {
    /* sem storage (aba privada): o tema vale só nesta página */
  }
}
