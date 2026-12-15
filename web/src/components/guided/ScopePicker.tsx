import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { covers, describeScope, SCOPE_GROUPS, scopeKind } from "../../scope";
import type { ScopeItem, TargetDatabase } from "../../types";

const bancos = (n: number) => (n === 1 ? "1 banco" : `${n} bancos`);

/**
 * Seletor de escopo da requisição: um botão com o escopo e para quem ele vale; ao abrir, a lista com busca (o
 * whitelabel e os clientes), cada um com quantos bancos cobre e se o schema já foi lido.
 * Setas, Enter e Esc funcionam na lista.
 */
export function ScopePicker({ value, scopes, targets, onChange }: {
  value: string;
  scopes: ScopeItem[];
  targets: TargetDatabase[] | null;
  onChange: (scope: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [cursor, setCursor] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);

  const count = (scope: string) => (targets ? targets.filter((t) => covers(scope, t.client)).length : null);
  const groups = useMemo(() => {
    const term = q.trim().toLowerCase();
    const hit = (s: ScopeItem) => !term || s.scope.includes(term) || describeScope(s.scope).includes(term);
    return SCOPE_GROUPS.map((g) => ({ ...g, items: scopes.filter((s) => scopeKind(s.scope) === g.kind && hit(s)) }))
      .filter((g) => g.items.length);
  }, [scopes, q]);
  const flat = groups.flatMap((g) => g.items);

  useEffect(() => {
    if (!open) { setQ(""); return; }   // fechar sem escolher não deixa a busca antiga para a próxima vez
    setCursor(Math.max(0, flat.findIndex((s) => s.scope === value)));
    search.current?.focus();
    const close = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (open) box.current?.querySelector(".scope-picker-option.active")?.scrollIntoView?.({ block: "nearest" });
  }, [open, cursor]);

  function pick(scope: string) { onChange(scope); setOpen(false); setQ(""); }
  function onKey(e: KeyboardEvent) {
    if (e.key === "Escape") { e.preventDefault(); setOpen(false); }
    else if (e.key === "ArrowDown") { e.preventDefault(); setCursor((c) => Math.min(flat.length - 1, c + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setCursor((c) => Math.max(0, c - 1)); }
    else if (e.key === "Enter") { e.preventDefault(); if (flat[cursor]) pick(flat[cursor].scope); }
  }

  const n = count(value);
  return (
    <div className="scope-picker" ref={box}>
      <span className="scope-picker-label" id="scope-label">Escopo</span>
      <button type="button" id="scope" className="scope-picker-button" aria-haspopup="listbox" aria-expanded={open}
        aria-labelledby="scope-label scope" onClick={() => setOpen(!open)}>
        <span className="scope-picker-value"><code>{value}</code><span aria-hidden="true">▾</span></span>
        <span className="muted small">{describeScope(value)}{n !== null && ` · ${bancos(n)}`}</span>
      </button>
      {open && (
        <div className="scope-picker-pop" onKeyDown={onKey}>
          <input ref={search} className="scope-picker-search" aria-label="Buscar escopo" placeholder="Buscar escopo ou banco"
            value={q} onChange={(e) => { setQ(e.target.value); setCursor(0); }} />
          <div role="listbox" aria-label="Escopos" className="scope-picker-list">
            {!flat.length && <p className="muted small" style={{ padding: "8px 12px" }}>Nenhum escopo com "{q}".</p>}
            {groups.map((g) => (
              <div key={g.kind} role="group" aria-label={g.label}>
                <div className="scope-picker-group">{g.label}</div>
                {g.items.map((s) => {
                  const i = flat.indexOf(s);
                  const c = count(s.scope);
                  return (
                    <div key={s.scope} role="option" aria-selected={s.scope === value} tabIndex={-1}
                      className={`scope-picker-option ${i === cursor ? "active" : ""} ${s.scope === value ? "on" : ""}`}
                      onMouseEnter={() => setCursor(i)} onClick={() => pick(s.scope)}>
                      <code>{s.scope}</code>
                      <span className="muted small">{describeScope(s.scope)}{s.schema_ready ? "" : " · lendo o schema…"}</span>
                      {c !== null && <span className="scope-picker-count">{bancos(c)}</span>}
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
