import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { Switch } from "../components/Switch";
import { DiscordPreview, PART_LABEL, type PartKey } from "./DiscordPreview";
import { EmojiPicker } from "./EmojiPicker";
import type { MdContext } from "./Markdown";
import {
  buildPreview, fill, hex, limitLabel, parseHex, previewValues, unknownVars,
} from "./render";
import type {
  AlertButton, AlertCatalog, AlertConditions, AlertDetail, AlertDiscord, AlertEnv, AlertEvent, AlertFilter, AlertPerson,
  AlertRule, AlertRuleIn, AlertTemplate, AlertTestTarget,
} from "./types";

const STEPS = ["Quando", "Para onde", "Mensagem"] as const;
const DEFAULT_COLOR = 0x5865f2;
const SWATCHES: [number, string][] = [
  [0x5865f2, "Azul"], [0x23a55a, "Verde"], [0xed4245, "Vermelho"], [0xf0b232, "Amarelo"], [0x80848e, "Cinza"], [0x9b59b6, "Roxo"],
];
const ENVS: AlertEnv[] = ["dev", "stg", "prod"];
const KINDS: [AlertConditions["kinds"][number], string][] = [["apply", "Deploy"], ["rollback", "Rollback"]];
const COLORS: [AlertConditions["colors"][number], string][] = [["yellow", "Amarelo"], ["red", "Vermelho"]];
const MAX_DETAILS = 25;
const MAX_BUTTONS = 5;
const DEFAULT_STALE_HOURS = 6;

const EMPTY_CONDITIONS: AlertConditions = {
  scopes: [], environments: [], kinds: [], colors: [], skip_self: false, requester_without_merge: false,
};

const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
const toggle = <T,>(list: T[], v: T) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

/** O rascunho de uma regra nova: o primeiro evento do catálogo e um card simples para começar. */
export function blankRule(catalog: AlertCatalog): AlertRuleIn {
  const ev = catalog.events[0];
  return {
    name: "", event: ev?.key ?? "", enabled: true, conditions: { ...EMPTY_CONDITIONS }, channel_id: null,
    role_ids: [], user_ids: [], mention_user_ids: [], dm_requester: false, dm_actor: false,
    template: {
      layout: "v2", color: DEFAULT_COLOR, emoji: null, content: "", title: ev?.label ?? "", title_link: "", author: "",
      description: "", details: [], thumbnail: "", image: "", footer: { text: "Hub de Migrations", timestamp: true },
      item: "", buttons: [],
    },
    params: ev?.periodic ? { stale_hours: DEFAULT_STALE_HOURS } : {},
  };
}

/** A regra do servidor sem os campos de controle (o que o PUT aceita). */
export function ruleToIn(r: AlertRule): AlertRuleIn {
  return {
    name: r.name, event: r.event, enabled: r.enabled, conditions: r.conditions, channel_id: r.channel_id, role_ids: r.role_ids,
    user_ids: r.user_ids, mention_user_ids: r.mention_user_ids, dm_requester: r.dm_requester, dm_actor: r.dm_actor,
    template: r.template, params: r.params,
  };
}

/** Os campos de texto do card, por chave (`title`, `d:0:value`, `b:1:label`...): a inserção de variável usa isto. */
function getText(t: AlertTemplate, key: string): string {
  const [k, i, f] = key.split(":");
  if (k === "d") return (t.details[Number(i)] as Record<string, unknown> | undefined)?.[f] as string ?? "";
  if (k === "b") return (t.buttons[Number(i)] as Record<string, unknown> | undefined)?.[f] as string ?? "";
  if (k === "footer") return t.footer.text;
  return (t as unknown as Record<string, string>)[k] ?? "";
}

function setText(t: AlertTemplate, key: string, value: string): AlertTemplate {
  const [k, i, f] = key.split(":");
  if (k === "d") return { ...t, details: t.details.map((d, j) => (j === Number(i) ? { ...d, [f]: value } : d)) };
  if (k === "b") return { ...t, buttons: t.buttons.map((b, j) => (j === Number(i) ? { ...b, [f]: value } : b)) };
  if (k === "footer") return { ...t, footer: { ...t.footer, text: value } };
  return { ...t, [k]: value };
}

const DEFAULT_KEY: Record<PartKey, string> = {
  content: "content", title: "title", description: "description", details: "d:0:value", item: "item",
  buttons: "b:0:label", footer: "footer", media: "image",
};

/** O evento trocado: o que o novo evento não tem (filtros, DM, links, linha de item) sai da regra. */
function changeEvent(r: AlertRuleIn, ev: AlertEvent): AlertRuleIn {
  const c = { ...r.conditions };
  (Object.keys(EMPTY_CONDITIONS) as AlertFilter[]).forEach((f) => {
    if (!ev.filters.includes(f)) (c as Record<string, unknown>)[f] = EMPTY_CONDITIONS[f];
  });
  const t = r.template;
  return {
    ...r, event: ev.key, conditions: c, dm_requester: r.dm_requester && ev.has_requester, dm_actor: r.dm_actor && ev.has_actor,
    template: {
      ...t, title_link: ev.links.includes(t.title_link) ? t.title_link : "", item: ev.item_vars.length ? t.item : "",
      buttons: t.buttons.filter((b) => !b.link || ev.links.includes(b.link)),
    },
    params: ev.periodic ? { stale_hours: r.params.stale_hours ?? DEFAULT_STALE_HOURS } : {},
  };
}

/** O que `PUT/POST /alerts/rules` recebe: o rascunho com os textos aparados e sem o que o evento não usa. */
export function toBody(r: AlertRuleIn, ev: AlertEvent | undefined): AlertRuleIn {
  const t = r.template;
  return {
    ...r, name: r.name.trim(),
    template: {
      ...t, thumbnail: t.thumbnail.trim(), image: t.image.trim(),
      buttons: t.buttons.map((b) => ({ ...b, url: b.link ? "" : b.url.trim() })),
      item: ev?.item_vars.length ? t.item : "",
    },
    params: ev?.periodic ? { stale_hours: r.params.stale_hours ?? DEFAULT_STALE_HOURS } : {},
  };
}

type Props = {
  rule: AlertRule | null;
  catalog: AlertCatalog;
  discord: AlertDiscord;
  onClose: () => void;
  onSaved: (rule: AlertRule) => void;
  onDeleted: (rule: AlertRule) => void;
};

/**
 * O editor de uma regra de alerta, em três passos: Quando (evento e filtros), Para onde (canal, cargos, pessoas e DMs) e
 * Mensagem (prévia do card à esquerda; aparência e a parte selecionada à direita, com contadores de limite e
 * `{{variáveis}}` inseridas onde está o cursor). A prévia usa os valores de exemplo do catálogo, como o "Enviar teste".
 */
export function RuleEditor({ rule, catalog, discord, onClose, onSaved, onDeleted }: Props) {
  const [draft, setDraft] = useState<AlertRuleIn>(() => (rule ? ruleToIn(rule) : blankRule(catalog)));
  const [step, setStep] = useState(0);
  const [part, setPart] = useState<PartKey>("title");
  const [view, setView] = useState<"channel" | "dm">("channel");
  const [people, setPeople] = useState<Record<number, AlertPerson>>({});
  const [scopes, setScopes] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const ev = useMemo(() => catalog.events.find((e) => e.key === draft.event), [catalog, draft.event]);
  const t = draft.template;
  const patch = (p: Partial<AlertRuleIn>) => { setNotice(null); setDraft((d) => ({ ...d, ...p })); };
  const patchT = (p: Partial<AlertTemplate>) => { setNotice(null); setDraft((d) => ({ ...d, template: { ...d.template, ...p } })); };

  const addPeople = useCallback((list: AlertPerson[]) =>
    setPeople((cur) => ({ ...cur, ...Object.fromEntries(list.map((p) => [p.id, p])) })), []);

  useEffect(() => {
    let live = true;
    api.alertPeople(undefined, 50).then((r) => { if (live) addPeople(r.items); }).catch(() => undefined);
    // as pessoas já gravadas na regra podem não estar entre as 50 primeiras
    const saved = [...new Set([...(rule?.user_ids ?? []), ...(rule?.mention_user_ids ?? [])])].slice(0, 100);
    if (saved.length) api.alertPeopleByIds(saved).then((r) => { if (live) addPeople(r.items); }).catch(() => undefined);
    api.listScopes().then((r) => { if (live) setScopes(r.items.map((s) => s.scope)); }).catch(() => undefined);
    return () => { live = false; };
  }, [addPeople, rule]);

  // --- campos de texto com inserção de variável na posição do cursor ---
  const refs = useRef(new Map<string, HTMLInputElement | HTMLTextAreaElement>());
  const last = useRef<{ key: string; pos: number } | null>(null);
  const pending = useRef<{ key: string; pos: number } | null>(null);
  useEffect(() => {
    const p = pending.current;
    if (!p) return;
    pending.current = null;
    const el = refs.current.get(p.key);
    if (el) { el.focus(); el.setSelectionRange(p.pos, p.pos); last.current = p; }
  });

  const values = useMemo(() => previewValues(ev, draft, people), [ev, draft, people]);

  const text = (key: string, label: string, o: { max?: number; multiline?: boolean; rows?: number; placeholder?: string; hideLabel?: boolean; mono?: boolean } = {}) => {
    const v = getText(t, key);
    const n = fill(v, values).length;
    const track = (e: { currentTarget: HTMLInputElement | HTMLTextAreaElement }) => {
      last.current = { key, pos: e.currentTarget.selectionStart ?? v.length };
    };
    const props = {
      "aria-label": label, value: v, placeholder: o.placeholder,
      ref: (el: HTMLInputElement | HTMLTextAreaElement | null) => { if (el) refs.current.set(key, el); else refs.current.delete(key); },
      onFocus: track, onSelect: track, onKeyUp: track, onClick: track,
      onChange: (e: { currentTarget: HTMLInputElement | HTMLTextAreaElement }) => {
        track(e);
        const val = e.currentTarget.value;
        setNotice(null);
        setDraft((d) => ({ ...d, template: setText(d.template, key, val) }));
      },
      className: o.mono ? "mono" : undefined,
    };
    const field = o.multiline ? <textarea rows={o.rows ?? 3} {...props} /> : <input {...props} />;
    if (o.hideLabel) return field;
    return (
      <label>
        <span className="row spread" style={{ gap: 6 }}>{label}
          {o.max ? <span className={n > o.max ? "count over" : "count"}>{n}/{o.max}</span> : null}</span>
        {field}
      </label>
    );
  };

  function insertVar(token: string) {
    let key = last.current?.key;
    if (!key || !refs.current.has(key)) key = DEFAULT_KEY[part];
    if (!refs.current.has(key)) return;
    const cur = getText(t, key);
    const pos = key === last.current?.key ? Math.min(last.current.pos, cur.length) : cur.length;
    pending.current = { key, pos: pos + token.length };
    patchT(setText(t, key, cur.slice(0, pos) + token + cur.slice(pos)));
  }

  // --- prévia ---
  const model = useMemo(() => buildPreview(t, ev, values), [t, ev, values]);
  const ctx: MdContext = useMemo(() => ({
    names: {
      ...catalog.sample_names,
      ...Object.fromEntries(Object.values(people).filter((p) => p.discord_user_id).map((p) => [p.discord_user_id!, p.name || p.github_login])),
    },
    roles: Object.fromEntries(discord.roles.map((r) => [r.id, { name: r.name, color: r.color }])),
  }), [catalog, people, discord.roles]);
  const channelName = discord.channels.find((c) => c.id === draft.channel_id)?.name ?? "";
  const limit = limitLabel(model);
  const unknown = unknownVars(t, ev);

  // --- ações ---
  function problem(): string | null {
    if (!draft.name.trim()) return "Dê um nome para a regra.";
    if (unknown.length) return `Variável que este evento não tem: ${unknown.map((k) => `{{${k}}}`).join(", ")}.`;
    return null;
  }

  async function save() {
    const bad = problem();
    if (bad) { setError(bad); return; }
    setBusy(true);
    setError(null);
    try {
      const body = toBody(draft, ev);
      onSaved(rule ? await api.updateAlertRule(rule.id, body) : await api.createAlertRule(body));
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }

  async function sendTest(target: AlertTestTarget) {
    const bad = problem();
    if (bad) { setError(bad); return; }
    const where = target === "channel" ? `o canal #${channelName || draft.channel_id}` : "você, por DM";
    if (!window.confirm(`Enviar uma mensagem de teste para ${where}? Ela sai com os valores de exemplo, como na prévia.`)) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await api.testAlert(toBody(draft, ev), target);
      setNotice(target === "channel" ? `Teste enviado para #${channelName || draft.channel_id}.` : "Teste enviado por DM para você.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!rule) return;
    if (!window.confirm(`Excluir a regra “${rule.name}”? Ela deixa de avisar e não dá para desfazer.`)) return;
    setBusy(true);
    try { await api.deleteAlertRule(rule.id); onDeleted(rule); }
    catch (e) { setError((e as Error).message); setBusy(false); }
  }

  const last2 = step === STEPS.length - 1;
  return (
    <section className="stack alert-editor" style={{ gap: 16 }}>
      <div className="row" style={{ gap: 8 }}>
        <button type="button" className="linklike" onClick={onClose}>Alertas</button>
        <span className="muted">›</span>
        <h1 style={{ margin: 0, fontSize: 18 }}>{draft.name.trim() || (rule ? rule.name : "Nova regra")}</h1>
        {rule?.seed_key && <span className="badge">padrão do hub</span>}
      </div>

      {!discord.configured && (
        <div className="alert warn" role="status">
          O bot do Discord não está configurado neste hub (HUB_DISCORD_BOT_TOKEN e HUB_DISCORD_GUILD_ID). Dá para montar a
          regra, mas a lista de canais, cargos e emojis fica vazia e o teste não envia.
        </div>
      )}
      {discord.error && <div className="alert warn" role="status">{discord.error}</div>}
      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}

      <ol className="steps" aria-label="Passos">
        {STEPS.map((label, i) => (
          <li key={label}>
            <button type="button" aria-current={i === step ? "step" : undefined} className={i < step ? "done" : undefined}
              onClick={() => setStep(i)}><span className="num">{i + 1}</span>{label}</button>
          </li>
        ))}
      </ol>

      {step === 0 && <WhenStep draft={draft} ev={ev} catalog={catalog} scopes={scopes} patch={patch}
        onEvent={(e) => { setNotice(null); setDraft((d) => changeEvent(d, e)); }} />}

      {step === 1 && <WhereStep draft={draft} ev={ev} discord={discord} people={people} addPeople={addPeople} patch={patch} />}

      {step === 2 && (
        <div className="msg-grid">
          <div className="msg-preview">
            <div className="row spread">
              <h2 style={{ margin: 0 }}>Mensagem</h2>
              <div className="segmented" role="group" aria-label="Onde ver">
                <label className={view === "channel" ? "on" : undefined}>
                  <input type="radio" name="view" checked={view === "channel"} onChange={() => setView("channel")} />Canal</label>
                <label className={view === "dm" ? "on" : undefined}>
                  <input type="radio" name="view" checked={view === "dm"} onChange={() => setView("dm")} />DM</label>
              </div>
            </div>
            <DiscordPreview model={model} ctx={ctx} view={view} channel={channelName} selected={part} onPart={setPart} />
            <span className={limit.over ? "small over" : "small muted"} data-testid="limite">{limit.text}</span>
            {unknown.length > 0 && (
              <span className="small over" role="status">
                {unknown.map((k) => `{{${k}}}`).join(", ")} não {unknown.length === 1 ? "existe" : "existem"} neste evento.</span>
            )}
          </div>

          <div className="msg-side">
            <section className="panel">
              <div className="row spread">
                <h2 style={{ margin: 0 }}>Aparência</h2>
                <div className="segmented" role="group" aria-label="Layout">
                  <label className={t.layout === "v2" ? "on" : undefined}>
                    <input type="radio" name="layout" checked={t.layout === "v2"} onChange={() => patchT({ layout: "v2" })} />Layout novo</label>
                  <label className={t.layout === "embed" ? "on" : undefined}>
                    <input type="radio" name="layout" checked={t.layout === "embed"} onChange={() => patchT({ layout: "embed" })} />Layout antigo</label>
                </div>
              </div>
              <div className="row" style={{ gap: 20 }}>
                <div className="row" style={{ gap: 8 }}>
                  <span className="small muted">Emoji</span>
                  <EmojiPicker label="Emoji do título" value={t.emoji} server={discord.emojis} onChange={(emoji) => patchT({ emoji })} />
                </div>
                <ColorField value={t.color} onChange={(color) => patchT({ color })} />
              </div>
            </section>

            <section className="panel">
              <h2 style={{ margin: 0 }}>{PART_LABEL[part]}</h2>
              <div className="part-tabs" role="tablist" aria-label="Partes do card">
                {(Object.keys(PART_LABEL) as PartKey[]).filter((k) => k !== "item" || ev?.item_vars.length).map((k) => (
                  <button key={k} type="button" role="tab" aria-selected={part === k} onClick={() => setPart(k)}>{PART_LABEL[k]}</button>
                ))}
              </div>
              <div className="row" style={{ gap: 6 }}>
                <span className="small muted">Variáveis</span>
                {[...(ev?.vars ?? []), ...(part === "item" ? ev?.item_vars ?? [] : [])].map((v) => (
                  <button key={v.key} type="button" className="var-chip" title={`${v.label}: ${v.sample || "(vazio)"}`}
                    onMouseDown={(e) => e.preventDefault()} onClick={() => insertVar(`{{${v.key}}}`)}>{`{{${v.key}}}`}</button>
                ))}
              </div>

              {part === "content" && text("content", "Texto acima do card", { max: 2000 })}

              {part === "title" && (
                <div className="title-row">
                  {text("title", "Título", { max: 256 })}
                  <label>Link do título
                    <select aria-label="Link do título" value={t.title_link} onChange={(e) => patchT({ title_link: e.target.value })}>
                      <option value="">Sem link</option>
                      {catalog.links.filter((l) => ev?.links.includes(l.key)).map((l) => <option key={l.key} value={l.key}>{l.label}</option>)}
                    </select>
                  </label>
                </div>
              )}

              {part === "description" && (
                <>
                  {t.layout === "embed" && text("author", "Autor", { max: 256 })}
                  {text("description", "Descrição", { max: 4000, multiline: true, rows: 4 })}
                </>
              )}

              {part === "item" && text("item", "Linha de cada item", { max: 1000, multiline: true, rows: 2 })}

              {part === "details" && (
                <DetailsEditor details={t.details} text={text}
                  onChange={(details) => patchT({ details })} />
              )}

              {part === "buttons" && (
                <ButtonsEditor buttons={t.buttons} ev={ev} catalog={catalog} discord={discord} text={text}
                  onChange={(buttons) => patchT({ buttons })} />
              )}

              {part === "footer" && (
                <div className="row" style={{ gap: 12, alignItems: "flex-end" }}>
                  <div style={{ flex: 1, minWidth: 220 }}>{text("footer", "Rodapé", { max: 2048 })}</div>
                  <label className="inline">
                    <input type="checkbox" checked={t.footer.timestamp}
                      onChange={(e) => patchT({ footer: { ...t.footer, timestamp: e.target.checked } })} />Data e hora</label>
                </div>
              )}

              {part === "media" && (
                <div className="form-grid">
                  {text("thumbnail", "Miniatura (URL https)", { placeholder: "https://…", mono: true })}
                  {text("image", "Imagem grande (URL https)", { placeholder: "https://…", mono: true })}
                </div>
              )}
            </section>
          </div>
        </div>
      )}

      <div className="savebar alert-actions">
        <div className="row" style={{ gap: 8 }}>
          <button type="button" disabled={step === 0} onClick={() => setStep(step - 1)}>Voltar</button>
          <button type="button" onClick={onClose}>Cancelar</button>
          {rule && <button type="button" className="danger" disabled={busy} onClick={remove}>Excluir regra</button>}
        </div>
        <div className="row" style={{ gap: 8 }}>
          <button type="button" disabled={busy || !draft.channel_id} title={draft.channel_id ? undefined : "Escolha um canal no passo Para onde."}
            onClick={() => sendTest("channel")}>Enviar teste ao canal</button>
          <button type="button" disabled={busy} onClick={() => sendTest("me")}>Enviar teste para mim</button>
          {!last2 && <button type="button" className="primary" onClick={() => setStep(step + 1)}>Próximo</button>}
          <button type="button" className={last2 ? "primary" : undefined} disabled={busy} onClick={save}>
            {busy ? "Salvando…" : "Salvar regra"}</button>
        </div>
      </div>
    </section>
  );
}

// --- passo 1: Quando ---

function EventCombo({ catalog, value, onPick }: { catalog: AlertCatalog; value: string; onPick: (e: AlertEvent) => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);

  const needle = norm(q.trim());
  const groups = useMemo(() => {
    const out: { group: string; items: AlertEvent[] }[] = [];
    for (const e of catalog.events) {
      if (needle && !norm(`${e.label} ${e.group}`).includes(needle)) continue;
      const g = out.find((x) => x.group === e.group);
      if (g) g.items.push(e); else out.push({ group: e.group, items: [e] });
    }
    return out;
  }, [catalog, needle]);
  const current = catalog.events.find((e) => e.key === value);

  return (
    <div className="combo" ref={box} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <span id="ev-label" className="small muted">Evento</span>
      <button type="button" role="combobox" aria-labelledby="ev-label" aria-haspopup="listbox" aria-expanded={open}
        aria-controls="ev-list" onClick={() => setOpen(!open)}>
        <span>{current?.label ?? "Escolher…"}</span><span aria-hidden="true" className="muted">▾</span>
      </button>
      {open && (
        <div className="combo-pop">
          <input type="search" aria-label="Buscar evento" placeholder="buscar evento" value={q} autoFocus
            onChange={(e) => setQ(e.target.value)} />
          <div id="ev-list" role="listbox" aria-labelledby="ev-label" className="combo-list">
            {groups.map((g) => (
              <div key={g.group} role="group" aria-label={g.group}>
                <div className="eyebrow combo-group" aria-hidden="true">{g.group}</div>
                {g.items.map((e) => (
                  <div key={e.key} role="option" tabIndex={0} aria-selected={e.key === value}
                    className={e.key === value ? "on" : undefined}
                    onClick={() => { onPick(e); setOpen(false); setQ(""); }}
                    onKeyDown={(k) => { if (k.key === "Enter" || k.key === " ") { k.preventDefault(); onPick(e); setOpen(false); setQ(""); } }}>
                    {e.label}</div>
                ))}
              </div>
            ))}
            {!groups.length && <span className="muted small combo-empty">Nenhum evento com “{q}”.</span>}
          </div>
        </div>
      )}
    </div>
  );
}

function Chips<T extends string>({ label, options, value, onChange }: {
  label: string; options: [T, string][]; value: T[]; onChange: (v: T[]) => void;
}) {
  return (
    <div className="row" style={{ gap: 6 }} role="group" aria-label={label}>
      <span className="small muted chip-label">{label}</span>
      {options.map(([k, text]) => (
        <button key={k} type="button" className={`chip${value.includes(k) ? " on" : ""}`} aria-pressed={value.includes(k)}
          onClick={() => onChange(toggle(value, k))}>{text}</button>
      ))}
      {!value.length && <span className="small muted">todos</span>}
    </div>
  );
}

function WhenStep({ draft, ev, catalog, scopes, patch, onEvent }: {
  draft: AlertRuleIn; ev: AlertEvent | undefined; catalog: AlertCatalog; scopes: string[];
  patch: (p: Partial<AlertRuleIn>) => void; onEvent: (e: AlertEvent) => void;
}) {
  const c = draft.conditions;
  const setC = (p: Partial<AlertConditions>) => patch({ conditions: { ...c, ...p } });
  const has = (f: AlertFilter) => !!ev?.filters.includes(f);
  const scopeOptions = [...new Set([...scopes, ...c.scopes])].map((s): [string, string] => [s, s]);
  return (
    <section className="panel step-panel">
      <h2 style={{ margin: 0 }}>Quando</h2>
      <div className="form-grid">
        <label>Nome da regra
          <input aria-label="Nome da regra" value={draft.name} maxLength={100} onChange={(e) => patch({ name: e.target.value })} />
        </label>
        <EventCombo catalog={catalog} value={draft.event} onPick={onEvent} />
      </div>
      {ev?.periodic && (
        <label style={{ maxWidth: 260 }}>Horas úteis paradas até avisar
          <input type="number" aria-label="Horas úteis" min={1} step={1}
            value={draft.params.stale_hours ?? DEFAULT_STALE_HOURS}
            onChange={(e) => patch({ params: { ...draft.params, stale_hours: Number(e.target.value) } })} />
        </label>
      )}
      {has("environments") && <Chips label="Ambiente" options={ENVS.map((e): [AlertEnv, string] => [e, e])}
        value={c.environments} onChange={(environments) => setC({ environments })} />}
      {has("scopes") && <Chips label="Escopo" options={scopeOptions} value={c.scopes} onChange={(s) => setC({ scopes: s })} />}
      {has("kinds") && <Chips label="Tipo" options={KINDS} value={c.kinds} onChange={(kinds) => setC({ kinds })} />}
      {has("colors") && <Chips label="Cor do drift" options={COLORS} value={c.colors} onChange={(colors) => setC({ colors })} />}
      {has("skip_self") && (
        <label className="inline"><input type="checkbox" checked={c.skip_self} onChange={(e) => setC({ skip_self: e.target.checked })} />
          Ignorar quando quem fez é quem pediu</label>
      )}
      {has("requester_without_merge") && (
        <label className="inline"><input type="checkbox" checked={c.requester_without_merge}
          onChange={(e) => setC({ requester_without_merge: e.target.checked })} />
          Só quando quem pediu não pode fechar versão</label>
      )}
      <div className="row" style={{ gap: 8 }}>
        <Switch checked={draft.enabled} label="Regra ativa" onChange={(enabled) => patch({ enabled })} />
        <span className="small">{draft.enabled ? "Regra ativa" : "Regra inativa: não avisa ninguém"}</span>
      </div>
    </section>
  );
}

// --- passo 2: Para onde ---

function PeoplePicker({ onPick, taken, addPeople }: {
  onPick: (p: AlertPerson) => void; taken: Set<number>; addPeople: (l: AlertPerson[]) => void;
}) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AlertPerson[]>([]);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    let live = true;
    const timer = setTimeout(() => {
      api.alertPeople(q.trim() || undefined, 20).then((r) => { if (live) { setItems(r.items); addPeople(r.items); } }).catch(() => undefined);
    }, 200);
    return () => { live = false; clearTimeout(timer); };
  }, [q, open, addPeople]);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const shown = items.filter((p) => !taken.has(p.id));
  return (
    <div className="combo" ref={box} onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <label>Adicionar pessoa
        <input type="search" aria-label="Adicionar pessoa" placeholder="login ou nome" value={q}
          onFocus={() => setOpen(true)} onChange={(e) => { setQ(e.target.value); setOpen(true); }} />
      </label>
      {open && (
        <div className="combo-pop people-pop">
          <div className="combo-list" role="listbox" aria-label="Pessoas">
            {shown.map((p) => (
              <button key={p.id} type="button" role="option" aria-selected={false} disabled={!p.discord_user_id}
                title={p.discord_user_id ? undefined : "Sem Discord vinculado: não dá para marcar nem mandar DM."}
                onClick={() => { onPick(p); setOpen(false); setQ(""); }}>
                {p.name || p.github_login} <span className="mono small muted">{p.github_login}</span>
                {!p.discord_user_id && <span className="small muted"> (sem Discord)</span>}
              </button>
            ))}
            {!shown.length && <span className="muted small combo-empty">Ninguém encontrado.</span>}
          </div>
        </div>
      )}
    </div>
  );
}

function WhereStep({ draft, ev, discord, people, addPeople, patch }: {
  draft: AlertRuleIn; ev: AlertEvent | undefined; discord: AlertDiscord; people: Record<number, AlertPerson>;
  addPeople: (l: AlertPerson[]) => void; patch: (p: Partial<AlertRuleIn>) => void;
}) {
  const groups = useMemo(() => {
    const out: { name: string; items: AlertDiscord["channels"] }[] = [];
    for (const c of discord.channels) {
      const name = c.parent ?? "Sem categoria";
      const g = out.find((x) => x.name === name);
      if (g) g.items.push(c); else out.push({ name, items: [c] });
    }
    return out;
  }, [discord.channels]);
  const known = discord.channels.some((c) => c.id === draft.channel_id);
  const ids = [...new Set([...draft.user_ids, ...draft.mention_user_ids])];
  const taken = new Set(ids);
  const label = (id: number) => people[id]?.name || people[id]?.github_login || `pessoa ${id}`;
  const hasChannel = !!draft.channel_id;

  function addPerson(p: AlertPerson) {
    addPeople([p]);
    patch({ user_ids: [...draft.user_ids, p.id] });
  }
  function drop(id: number) {
    patch({ user_ids: draft.user_ids.filter((x) => x !== id), mention_user_ids: draft.mention_user_ids.filter((x) => x !== id) });
  }

  return (
    <section className="panel step-panel">
      <h2 style={{ margin: 0 }}>Para onde</h2>
      <div className="form-grid">
        {discord.channels.length > 0 ? (
          <label>Canal
            <select aria-label="Canal" value={draft.channel_id ?? ""}
              onChange={(e) => patch({ channel_id: e.target.value || null })}>
              <option value="">Nenhum</option>
              {!known && draft.channel_id && <option value={draft.channel_id}>Canal {draft.channel_id}</option>}
              {groups.map((g) => (
                <optgroup key={g.name} label={g.name}>
                  {g.items.map((c) => <option key={c.id} value={c.id}>#{c.name}</option>)}
                </optgroup>
              ))}
            </select>
          </label>
        ) : (
          <label>ID do canal
            <input aria-label="ID do canal" className="mono" inputMode="numeric" placeholder="só números"
              value={draft.channel_id ?? ""} onChange={(e) => patch({ channel_id: e.target.value.trim() || null })} />
          </label>
        )}
        <PeoplePicker onPick={addPerson} taken={taken} addPeople={addPeople} />
      </div>

      <div className="row" style={{ gap: 6 }} role="group" aria-label="Cargos">
        <span className="small muted chip-label">Cargos</span>
        {discord.roles.map((r) => (
          <button key={r.id} type="button" className={`chip${draft.role_ids.includes(r.id) ? " on" : ""}`}
            aria-pressed={draft.role_ids.includes(r.id)} disabled={!hasChannel && !draft.role_ids.includes(r.id)}
            title={hasChannel ? undefined : "Marcar cargo precisa de um canal."}
            onClick={() => patch({ role_ids: toggle(draft.role_ids, r.id) })}>
            {r.color ? <span className="dot" style={{ background: hex(r.color) }} aria-hidden="true" /> : null}@{r.name}</button>
        ))}
        {draft.role_ids.filter((id) => !discord.roles.some((r) => r.id === id)).map((id) => (
          <button key={id} type="button" className="chip on" aria-pressed onClick={() => patch({ role_ids: toggle(draft.role_ids, id) })}>
            cargo {id}</button>
        ))}
        {!discord.roles.length && !draft.role_ids.length && <span className="small muted">O Discord não está configurado: sem lista de cargos.</span>}
      </div>

      <div className="stack" style={{ gap: 6 }}>
        <span className="small muted chip-label">DM</span>
        <div className="row" style={{ gap: 14 }}>
          {ev?.has_requester && (
            <label className="inline"><input type="checkbox" checked={draft.dm_requester}
              onChange={(e) => patch({ dm_requester: e.target.checked })} />Quem pediu</label>
          )}
          {ev?.has_actor && (
            <label className="inline"><input type="checkbox" checked={draft.dm_actor}
              onChange={(e) => patch({ dm_actor: e.target.checked })} />Quem fez</label>
          )}
          {!ev?.has_requester && !ev?.has_actor && <span className="small muted">Este evento não tem quem pediu nem quem fez.</span>}
        </div>
      </div>

      {ids.length > 0 && (
        <ul className="people-list" aria-label="Pessoas da regra">
          {ids.map((id) => (
            <li key={id} className="row spread">
              <span>{label(id)}{people[id] && <span className="mono small muted"> {people[id].github_login}</span>}</span>
              <span className="row" style={{ gap: 14 }}>
                <label className="inline">
                  <input type="checkbox" aria-label={`Marcar ${label(id)} no canal`} disabled={!hasChannel}
                    checked={draft.mention_user_ids.includes(id)}
                    onChange={() => patch({ mention_user_ids: toggle(draft.mention_user_ids, id) })} />Marcar no canal</label>
                <label className="inline">
                  <input type="checkbox" aria-label={`DM para ${label(id)}`} checked={draft.user_ids.includes(id)}
                    onChange={() => patch({ user_ids: toggle(draft.user_ids, id) })} />DM</label>
                <button type="button" aria-label={`Tirar ${label(id)}`} onClick={() => drop(id)}>×</button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// --- passo 3: partes do card ---

type TextFn = (key: string, label: string, o?: { max?: number; hideLabel?: boolean; placeholder?: string; mono?: boolean }) => JSX.Element;

function DetailsEditor({ details, text, onChange }: {
  details: AlertDetail[]; text: TextFn; onChange: (d: AlertDetail[]) => void;
}) {
  const set = (i: number, p: Partial<AlertDetail>) => onChange(details.map((d, j) => (j === i ? { ...d, ...p } : d)));
  const up = (i: number) => {
    if (i === 0) return;
    const a = details.slice();
    [a[i - 1], a[i]] = [a[i], a[i - 1]];
    onChange(a);
  };
  return (
    <div className="stack" style={{ gap: 8 }}>
      {details.map((d, i) => (
        <div key={i} className="row detail-row" style={{ gap: 8 }}>
          <select aria-label={`Tipo do detalhe ${i + 1}`} value={d.kind}
            onChange={(e) => set(i, { kind: e.target.value as AlertDetail["kind"] })}>
            <option value="field">Campo</option><option value="text">Texto</option>
            <option value="quote">Citação</option><option value="code">Código</option>
          </select>
          {text(`d:${i}:name`, `Nome do detalhe ${i + 1}`, { hideLabel: true, placeholder: "nome" })}
          {text(`d:${i}:value`, `Valor do detalhe ${i + 1}`, { hideLabel: true, placeholder: "valor" })}
          <label className="inline"><input type="checkbox" checked={d.inline} onChange={(e) => set(i, { inline: e.target.checked })} />
            lado a lado</label>
          <button type="button" aria-label={`Subir detalhe ${i + 1}`} disabled={i === 0} onClick={() => up(i)}>↑</button>
          <button type="button" aria-label={`Tirar detalhe ${i + 1}`} onClick={() => onChange(details.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <button type="button" style={{ justifySelf: "start" }} disabled={details.length >= MAX_DETAILS}
        onClick={() => onChange([...details, { kind: "field", name: "", value: "", inline: false }])}>Adicionar detalhe</button>
    </div>
  );
}

function ButtonsEditor({ buttons, ev, catalog, discord, text, onChange }: {
  buttons: AlertButton[]; ev: AlertEvent | undefined; catalog: AlertCatalog; discord: AlertDiscord; text: TextFn;
  onChange: (b: AlertButton[]) => void;
}) {
  const set = (i: number, p: Partial<AlertButton>) => onChange(buttons.map((b, j) => (j === i ? { ...b, ...p } : b)));
  const links = catalog.links.filter((l) => ev?.links.includes(l.key));
  return (
    <div className="stack" style={{ gap: 8 }}>
      {buttons.map((b, i) => (
        <div key={i} className="row detail-row" style={{ gap: 8 }}>
          <EmojiPicker label={`Emoji do botão ${i + 1}`} value={b.emoji} server={discord.emojis} onChange={(emoji) => set(i, { emoji })} />
          {text(`b:${i}:label`, `Rótulo do botão ${i + 1}`, { hideLabel: true, placeholder: "rótulo" })}
          <select aria-label={`Destino do botão ${i + 1}`} value={b.link || "url"}
            onChange={(e) => (e.target.value === "url" ? set(i, { link: "", url: b.url || "https://" }) : set(i, { link: e.target.value, url: "" }))}>
            {links.map((l) => <option key={l.key} value={l.key}>{l.label}</option>)}
            <option value="url">URL fixa</option>
          </select>
          {!b.link && text(`b:${i}:url`, `URL do botão ${i + 1}`, { hideLabel: true, placeholder: "https://…", mono: true })}
          <button type="button" aria-label={`Tirar botão ${i + 1}`} onClick={() => onChange(buttons.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <button type="button" style={{ justifySelf: "start" }} disabled={buttons.length >= MAX_BUTTONS}
        onClick={() => onChange([...buttons, links[0]
          ? { label: "Abrir", emoji: null, link: links[0].key, url: "" }
          : { label: "Abrir", emoji: null, link: "", url: "https://" }])}>Adicionar botão</button>
    </div>
  );
}

function ColorField({ value, onChange }: { value: number | null; onChange: (c: number | null) => void }) {
  const [typed, setTyped] = useState(value === null ? "" : hex(value));
  useEffect(() => { setTyped((cur) => (parseHex(cur) === value ? cur : value === null ? "" : hex(value))); }, [value]);
  return (
    <div className="row" style={{ gap: 8 }} role="group" aria-label="Cor da barra">
      <span className="small muted">Cor</span>
      {SWATCHES.map(([c, name]) => (
        <button key={c} type="button" className={`swatch${value === c ? " on" : ""}`} aria-label={name} aria-pressed={value === c}
          style={{ background: hex(c) }} onClick={() => onChange(c)} />
      ))}
      <input type="color" aria-label="Cor livre" className="swatch-input" value={hex(value ?? DEFAULT_COLOR).toLowerCase()}
        onChange={(e) => onChange(parseHex(e.target.value))} />
      <input aria-label="Cor em hex" className="mono hex-input" placeholder="#RRGGBB" value={typed}
        onChange={(e) => { setTyped(e.target.value); const c = parseHex(e.target.value); if (c !== null) onChange(c); }} />
      <button type="button" className={`chip${value === null ? " on" : ""}`} aria-pressed={value === null}
        onClick={() => onChange(value === null ? DEFAULT_COLOR : null)}>Sem cor</button>
    </div>
  );
}
