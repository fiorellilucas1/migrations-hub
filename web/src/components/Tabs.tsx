import { useState, type ReactNode } from "react";

export type Tab = { id: string; label: string; content: ReactNode };

/** Abas simples: mostra o conteúdo de uma por vez. Abre na primeira. */
export function Tabs({ tabs, label, panelClassName = "" }: { tabs: Tab[]; label: string; panelClassName?: string }) {
  const [active, setActive] = useState(tabs[0]?.id);
  const current = tabs.find((t) => t.id === active) ?? tabs[0];
  if (!current) return null;
  return (
    <>
      <div className="tabs" role="tablist" aria-label={label}>
        {tabs.map((t) => (
          <button key={t.id} type="button" role="tab" id={`tab-${t.id}`} aria-selected={t.id === current.id}
            aria-controls={`panel-${t.id}`} onClick={() => setActive(t.id)}>{t.label}</button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${current.id}`} aria-labelledby={`tab-${current.id}`} className={`stack ${panelClassName}`.trim()}>
        {current.content}
      </div>
    </>
  );
}
