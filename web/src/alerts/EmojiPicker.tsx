import { useEffect, useRef, useState } from "react";
import emojis from "../data/emojis.json";
import { emojiUrl } from "./Markdown";
import type { AlertEmoji, DiscordEmoji } from "./types";

const GROUPS = emojis as { cat: string; items: [string, string][] }[];

const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

const same = (a: AlertEmoji | null, b: AlertEmoji) =>
  !!a && (a.id ? a.id === b.id : !!a.unicode && a.unicode === b.unicode);

/** O emoji do alerta: o caractere (unicode) ou a imagem do emoji do servidor. */
export function EmojiView({ emoji }: { emoji: AlertEmoji | null }) {
  if (!emoji) return null;
  if (emoji.id) return <img className="dc-emoji" src={emojiUrl(emoji.id, emoji.animated)} alt={`:${emoji.name}:`} />;
  return <span>{emoji.unicode}</span>;
}

/**
 * Escolhe o emoji: os comuns (unicode, com busca pelo nome em português ou inglês) ou os do servidor do Discord.
 * "Sem emoji" volta a null. O painel abre embaixo do botão e fecha ao escolher, com Esc ou clicando fora.
 */
export function EmojiPicker({ value, onChange, server, label }: {
  value: AlertEmoji | null;
  onChange: (next: AlertEmoji | null) => void;
  server: DiscordEmoji[];
  label: string;
}) {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<"unicode" | "server">("unicode");
  const [query, setQuery] = useState("");
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  const pick = (next: AlertEmoji | null) => { onChange(next); setOpen(false); setQuery(""); };
  const q = norm(query.trim());
  const groups = GROUPS.map((g) => ({ cat: g.cat, items: g.items.filter(([, name]) => !q || norm(name).includes(q)) }))
    .filter((g) => g.items.length);
  const servers = server.filter((e) => !q || norm(e.name).includes(q));

  return (
    <div className="emoji-picker" ref={box} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <button type="button" className="emoji-trigger" aria-label={label} aria-expanded={open} onClick={() => setOpen(!open)}>
        {value ? <EmojiView emoji={value} /> : <span className="muted small">sem</span>}
      </button>
      {open && (
        <div className="emoji-pop" role="dialog" aria-label={`Escolher ${label.toLowerCase()}`}>
          <div className="row" style={{ gap: 8 }}>
            <div className="segmented" role="group" aria-label="Origem do emoji">
              <label className={tab === "unicode" ? "on" : undefined}>
                <input type="radio" name="emoji-tab" checked={tab === "unicode"} onChange={() => setTab("unicode")} />Emojis</label>
              <label className={tab === "server" ? "on" : undefined}>
                <input type="radio" name="emoji-tab" checked={tab === "server"} onChange={() => setTab("server")} />Do servidor</label>
            </div>
            <input type="search" aria-label="Buscar emoji" placeholder="buscar" value={query} style={{ flex: 1, minWidth: 120 }}
              onChange={(e) => setQuery(e.target.value)} autoFocus />
            <button type="button" onClick={() => pick(null)}>Sem emoji</button>
          </div>
          <div className="emoji-scroll">
            {tab === "unicode" && groups.map((g) => (
              <div key={g.cat} className="stack" style={{ gap: 4 }}>
                <span className="eyebrow">{g.cat}</span>
                <div className="emoji-grid">
                  {g.items.map(([ch, name]) => (
                    <button key={ch} type="button" aria-label={name.split(" ")[0]} title={name}
                      className={same(value, { unicode: ch }) ? "on" : undefined} onClick={() => pick({ unicode: ch })}>{ch}</button>
                  ))}
                </div>
              </div>
            ))}
            {tab === "unicode" && !groups.length && <span className="muted small">Nenhum emoji com “{query}”.</span>}
            {tab === "server" && (
              <div className="emoji-grid server">
                {servers.map((e) => (
                  <button key={e.id} type="button" className={same(value, { id: e.id }) ? "on" : undefined}
                    onClick={() => pick({ id: e.id, name: e.name, animated: e.animated })}>
                    <img className="dc-emoji" src={emojiUrl(e.id, e.animated)} alt="" />:{e.name}:
                  </button>
                ))}
                {!servers.length && (
                  <span className="muted small">{server.length ? `Nenhum emoji com “${query}”.` : "O servidor não tem emojis (ou o Discord não está configurado)."}</span>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
