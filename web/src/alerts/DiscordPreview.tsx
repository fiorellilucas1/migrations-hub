import type { KeyboardEvent, ReactNode } from "react";
import { EmojiView } from "./EmojiPicker";
import { inline, Markdown, type MdContext } from "./Markdown";
import { embedValue, hex, v2Details, type PreviewModel } from "./render";

/** As partes do card que a pessoa pode clicar para editar. */
export type PartKey = "content" | "title" | "description" | "details" | "item" | "buttons" | "footer" | "media";

export const PART_LABEL: Record<PartKey, string> = {
  content: "Texto acima do card", title: "Título", description: "Descrição", details: "Detalhes",
  item: "Linha de cada item", buttons: "Botões", footer: "Rodapé", media: "Imagens",
};

const NOW = "Hoje às 14:32";

function Part({ id, selected, onPart, children }: {
  id: PartKey; selected?: PartKey; onPart?: (p: PartKey) => void; children: ReactNode;
}) {
  if (!onPart) return <div className="dc-part static">{children}</div>;
  const on = selected === id;
  const key = (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onPart(id); } };
  return (
    <div role="button" tabIndex={0} className={`dc-part${on ? " on" : ""}`} aria-pressed={on}
      aria-label={`Editar: ${PART_LABEL[id].toLowerCase()}`} onClick={() => onPart(id)} onKeyDown={key}>
      {children}
    </div>
  );
}

/**
 * A prévia do card como o Discord mostra (escuro, sempre): layout novo (Components V2) ou antigo (embed), no canal
 * ou na DM. Com `onPart`, cada parte é clicável e seleciona o que o painel ao lado edita. Imagens são só um espaço
 * reservado: a prévia não baixa nada de fora.
 */
export function DiscordPreview({ model: m, ctx, view, channel, selected, onPart }: {
  model: PreviewModel; ctx: MdContext; view: "channel" | "dm"; channel: string;
  selected?: PartKey; onPart?: (p: PartKey) => void;
}) {
  const bar = m.color === null ? undefined : hex(m.color);
  const part = (id: PartKey, children: ReactNode) => <Part id={id} selected={selected} onPart={onPart}>{children}</Part>;
  const footer = [m.footerText, m.timestamp ? NOW : ""].filter(Boolean).join(m.layout === "v2" ? " · " : " • ");
  const title = m.title && (
    <span className={m.titleLinked ? "dc-link" : undefined}>{m.layout === "v2" ? inline(m.title, ctx) : m.title}</span>
  );
  const head = (m.emoji || m.title) && (
    <div className={m.layout === "v2" ? "dc-h3" : "dc-embed-title"}><EmojiView emoji={m.emoji} />{m.emoji && m.title ? " " : null}{title}</div>
  );

  return (
    <div className="dc" aria-label="Prévia do card">
      <div className="dc-bar">
        {view === "channel"
          ? <><span className="dc-hash">#</span><strong>{channel || "alertas"}</strong></>
          : <><span className="dc-av sm" aria-hidden="true">HM</span><strong>Hub de Migrations</strong><span className="dc-app">APP</span></>}
      </div>
      <div className="dc-msg">
        <span className="dc-av" aria-hidden="true">HM</span>
        <div className="dc-body">
          <div className="dc-who"><strong>Hub de Migrations</strong><span className="dc-app">APP</span><span className="dc-when">{NOW}</span></div>

          {m.content && part("content", <Markdown text={m.content} ctx={ctx} />)}

          {m.layout === "v2" ? (
            <div className="dc-v2" style={bar ? { borderLeftColor: bar } : undefined}>
              <div className="dc-split">
                <div className="dc-grow">
                  {head && part("title", head)}
                  {m.description && part("description", <Markdown text={m.description} ctx={ctx} />)}
                </div>
                {m.thumbnail && part("media", <span className="dc-thumb" aria-label="miniatura">miniatura</span>)}
              </div>
              {m.items && part("item", (
                <div className="dc-items">
                  {m.items.map((t, i) => (
                    <div key={i} className="dc-item"><Markdown text={t} ctx={ctx} /><span className="dc-btn">Abrir</span></div>
                  ))}
                </div>
              ))}
              {m.details.length > 0 && part("details", (
                <div className="dc-details">{v2Details(m.details).map((t, i) => <Markdown key={i} text={t} ctx={ctx} />)}</div>
              ))}
              {m.image && part("media", <span className="dc-image" aria-label="imagem">imagem</span>)}
              {footer && <><hr className="dc-hr" />{part("footer", <div className="dc-sub">{inline(footer, ctx)}</div>)}</>}
            </div>
          ) : (
            <div className="dc-embed" style={{ borderLeftColor: bar ?? "#1e1f22" }}>
              <div className="dc-split">
                <div className="dc-grow">
                  {m.author && <div className="dc-author"><span className="dc-av xs" aria-hidden="true">HM</span>{inline(m.author, ctx)}</div>}
                  {head && part("title", head)}
                  {(m.description || m.author) && part("description", m.description ? <Markdown text={m.description} ctx={ctx} /> : <span />)}
                </div>
                {m.thumbnail && part("media", <span className="dc-thumb" aria-label="miniatura">miniatura</span>)}
              </div>
              {m.items && part("item", (
                <div className="dc-items">{m.items.map((t, i) => <Markdown key={i} text={`${t} · [Abrir](https://hub)`} ctx={ctx} />)}</div>
              ))}
              {m.details.length > 0 && part("details", (
                <div className="dc-fields">
                  {m.details.map((d, i) => (
                    <div key={i} className={d.kind === "field" && d.inline ? "dc-field" : "dc-field wide"}>
                      {d.name && <div className="dc-field-name">{d.name}</div>}
                      <Markdown text={embedValue(d)} ctx={ctx} />
                    </div>
                  ))}
                </div>
              ))}
              {m.image && part("media", <span className="dc-image" aria-label="imagem">imagem</span>)}
              {footer && part("footer", <div className="dc-embed-footer"><span className="dc-av xs" aria-hidden="true">HM</span>{footer}</div>)}
            </div>
          )}

          {m.buttons.length > 0 && part("buttons", (
            <div className="dc-buttons">
              {m.buttons.map((b, i) => <span key={i} className="dc-btn"><EmojiView emoji={b.emoji} />{b.emoji ? " " : null}{b.label} ↗</span>)}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
