/**
 * A mensagem da prévia, montada como em backend/app/alerts/render.py: `{{variável}}` vira o valor de exemplo do
 * catálogo, `{{cargos}}` e `{{pessoas}}` viram o que a própria regra marca, e os dois layouts (novo e antigo) seguem
 * as mesmas regras de lá (detalhe vazio sai, campos lado a lado viram uma linha no layout novo, rodapé com data e hora).
 */
import type {
  AlertDetail, AlertEmoji, AlertEvent, AlertLayout, AlertPerson, AlertRuleIn, AlertTemplate,
} from "./types";

const VAR = /\{\{\s*([a-z_][a-z0-9_.]*)\s*\}\}/g;
/** O Discord aceita até 40 componentes por mensagem no layout novo; nos eventos em lista, até 10 itens. */
export const MAX_COMPONENTS = 40;
export const MAX_EMBED = 6000;

export function placeholders(text: string): string[] {
  return [...(text || "").matchAll(VAR)].map((m) => m[1]);
}

export function fill(text: string, values: Record<string, string>): string {
  return (text || "").replace(VAR, (m, k: string) => (k in values ? values[k] : m));
}

export function cut(text: string, n: number): string {
  return text.length <= n ? text : text.slice(0, n - 1) + "…";
}

const code = (text: string) => "```\n" + cut(text.replace(/```/g, "'''"), 1000) + "\n```";
const quote = (text: string) => cut((text.split("\n")).map((l) => `> ${l}`).join("\n"), 1024);

/** Menção como no hub (catalog.mention): `<@id>` se a pessoa vinculou o Discord; senão o login em negrito. */
export const mention = (p: AlertPerson) => (p.discord_user_id ? `<@${p.discord_user_id}>` : `**${p.github_login}**`);

/** Os valores da prévia: os exemplos do evento e as menções que a regra configura. */
export function previewValues(ev: AlertEvent | undefined,
  rule: Pick<AlertRuleIn, "role_ids" | "mention_user_ids" | "params">,
  people: Record<number, AlertPerson>): Record<string, string> {
  const values: Record<string, string> = Object.fromEntries((ev?.vars ?? []).map((v) => [v.key, v.sample]));
  values.cargos = rule.role_ids.map((r) => `<@&${r}>`).join(" ");
  values.pessoas = rule.mention_user_ids.map((id) => people[id]).filter(Boolean).map(mention).join(" ");
  // No lembrete, {{horas}} são as horas úteis que a própria regra configura.
  if (ev?.periodic && "horas" in values && rule.params.stale_hours) values.horas = String(rule.params.stale_hours);
  return values;
}

export type DetailText = { kind: AlertDetail["kind"]; name: string; value: string; inline: boolean };

/** Detalhes com as variáveis trocadas; detalhe com valor vazio sai (como em _detail_texts). */
export function detailTexts(details: AlertDetail[], values: Record<string, string>): DetailText[] {
  return details.flatMap((d) => {
    const value = fill(d.value, values).trim();
    return value ? [{ kind: d.kind, name: fill(d.name, values).trim(), value, inline: d.inline }] : [];
  });
}

/** Layout novo: cada detalhe vira um texto; campos lado a lado seguidos viram uma linha só, com ` · `. */
export function v2Details(items: DetailText[]): string[] {
  const out: string[] = [];
  let i = 0;
  while (i < items.length) {
    const d = items[i];
    if (d.kind === "field" && d.inline) {
      const row: string[] = [];
      while (i < items.length && items[i].kind === "field" && items[i].inline) {
        const { name, value } = items[i];
        row.push(name ? `**${name}** ${value}` : value);
        i++;
      }
      out.push(row.join(" · "));
      continue;
    }
    const head = d.name ? `**${d.name}**\n` : "";
    const body = d.kind === "quote" ? quote(d.value) : d.kind === "code" ? code(d.value) : d.value;
    out.push(d.kind !== "text" ? head + body : body);
    i++;
  }
  return out;
}

/** Valor de um campo no layout antigo. */
export const embedValue = (d: DetailText) =>
  cut(d.kind === "quote" ? quote(d.value) : d.kind === "code" ? code(d.value) : d.value, 1024);

export type PreviewModel = {
  layout: AlertLayout;
  color: number | null;
  emoji: AlertEmoji | null;
  content: string;
  title: string;
  titleLinked: boolean;
  author: string;
  description: string;
  details: DetailText[];
  thumbnail: string;
  image: string;
  footerText: string;
  timestamp: boolean;
  /** Eventos em lista (lembrete da Fila do DBA): as linhas dos itens; null nos outros. */
  items: string[] | null;
  buttons: { label: string; emoji: AlertEmoji | null }[];
};

const https = (s: string) => (s.startsWith("https://") ? s : "");

export function buildPreview(t: AlertTemplate, ev: AlertEvent | undefined, values: Record<string, string>): PreviewModel {
  const item = ev?.item_vars.length ? Object.fromEntries(ev.item_vars.map((v) => [v.key, v.sample])) : null;
  return {
    layout: t.layout,
    color: t.color,
    emoji: t.emoji,
    content: fill(t.content, values).trim(),
    title: cut(fill(t.title, values).trim(), 200),
    titleLinked: !!t.title_link && !!ev?.links.includes(t.title_link),
    author: t.layout === "embed" ? cut(fill(t.author, values).trim(), 256) : "",
    description: fill(t.description, values).trim().split("\n").map((l) => l.trim()).join("\n"),
    details: detailTexts(t.details, values),
    thumbnail: https(fill(t.thumbnail, values).trim()),
    image: https(fill(t.image, values).trim()),
    footerText: fill(t.footer.text, values).trim(),
    timestamp: t.footer.timestamp,
    // Como no "Enviar teste": um item de exemplo.
    items: item ? [fill(t.item, { ...values, ...item })] : null,
    buttons: t.buttons.map((b) => ({ label: fill(b.label, values), emoji: b.emoji })),
  };
}

/** Variáveis usadas que o evento não tem (o backend recusa ao salvar). */
export function unknownVars(t: AlertTemplate, ev: AlertEvent | undefined): string[] {
  if (!ev) return [];
  const known = new Set(ev.vars.map((v) => v.key));
  const texts = [t.content, t.title, t.author, t.description, t.thumbnail, t.image, t.footer.text,
    ...t.details.flatMap((d) => [d.name, d.value]), ...t.buttons.map((b) => b.label)];
  const bad = new Set(texts.flatMap(placeholders).filter((k) => !known.has(k)));
  const itemKnown = new Set([...known, ...ev.item_vars.map((v) => v.key)]);
  placeholders(t.item).filter((k) => !itemKnown.has(k)).forEach((k) => bad.add(k));
  return [...bad].sort();
}

/** O limite do Discord que mais aperta em cada layout, para mostrar embaixo da prévia. */
export function limitLabel(m: PreviewModel): { text: string; over: boolean } {
  if (m.layout === "embed") {
    const items = (m.items ?? []).join("\n");
    const total = m.title.length + m.description.length + items.length + m.author.length + m.footerText.length +
      m.details.reduce((n, d) => n + d.name.length + embedValue(d).length, 0);
    return {
      text: `Embed ${total}/${MAX_EMBED} caracteres · ${m.details.length}/25 campos`,
      over: total > MAX_EMBED || m.details.length > 25,
    };
  }
  const head = m.title || m.description ? (m.thumbnail ? 3 : 1) : 0;
  const items = m.items ? 1 + m.items.length * 3 : 0;
  const footer = m.footerText || m.timestamp ? 2 : 0;
  const n = (m.content ? 1 : 0) + 1 + head + items + v2Details(m.details).length + (m.image ? 1 : 0) + footer +
    (m.buttons.length ? 1 + m.buttons.length : 0);
  return { text: `Componentes ${n}/${MAX_COMPONENTS}`, over: n > MAX_COMPONENTS };
}

export const hex = (n: number) => "#" + n.toString(16).padStart(6, "0").toUpperCase();
export const parseHex = (s: string): number | null => {
  const m = /^#?([0-9a-fA-F]{6})$/.exec(s.trim());
  return m ? parseInt(m[1], 16) : null;
};
