import { useState } from "react";
import { applyTheme, readTheme, type ThemeChoice } from "../theme";

const NEXT: Record<ThemeChoice, ThemeChoice> = { system: "light", light: "dark", dark: "system" };
const LABEL: Record<ThemeChoice, string> = { system: "Sistema", light: "Claro", dark: "Escuro" };

function Icon({ choice }: { choice: ThemeChoice }) {
  const common = { width: 15, height: 15, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 2,
    strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true };
  if (choice === "light") return <svg {...common}><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>;
  if (choice === "dark") return <svg {...common}><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" /></svg>;
  return <svg {...common}><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M8 20h8M12 16v4" /></svg>;
}

/** Alterna Sistema → Claro → Escuro. */
export function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>(readTheme);
  const next = NEXT[choice];
  return (
    <button
      type="button"
      className="theme-toggle"
      aria-label={`Tema: ${LABEL[choice]}. Mudar para ${LABEL[next]}`}
      title={`Tema: ${LABEL[choice]}`}
      onClick={() => { applyTheme(next); setChoice(next); }}
    >
      <Icon choice={choice} />
      <span>{LABEL[choice]}</span>
    </button>
  );
}
