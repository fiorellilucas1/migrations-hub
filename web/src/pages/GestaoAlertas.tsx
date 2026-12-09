import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { RuleEditor } from "../alerts/RuleEditor";
import type { AlertCatalog, AlertDiscord, AlertRule } from "../alerts/types";
import { hex } from "../alerts/render";
import { Switch } from "../components/Switch";

const PER_PAGE = 8;

const norm = (s: string) => s.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();

/**
 * Gestão > Alertas: as regras de alerta do Discord (evento, destinos e mensagem), sem código. A lista tem busca, 8 por
 * página e a chave de ativa/inativa (vale na hora); "Nova regra" e "Editar" abrem o editor em passos.
 */
export function GestaoAlertas() {
  const [rules, setRules] = useState<AlertRule[] | null>(null);
  const [catalog, setCatalog] = useState<AlertCatalog | null>(null);
  const [discord, setDiscord] = useState<AlertDiscord | null>(null);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<AlertRule | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const fail = (e: Error) => { if (live) setError(e.message); };
    api.listAlertRules().then((r) => { if (live) setRules(r.items); }).catch(fail);
    api.alertCatalog().then((c) => { if (live) setCatalog(c); }).catch(fail);
    api.alertDiscord().then((d) => { if (live) setDiscord(d); })
      .catch((e: Error) => { if (live) setDiscord({ configured: false, error: e.message, channels: [], roles: [], emojis: [] }); });
    return () => { live = false; };
  }, []);

  const eventLabel = useMemo(
    () => Object.fromEntries((catalog?.events ?? []).map((e) => [e.key, e.label])), [catalog]);
  const channelName = (id: string | null) => discord?.channels.find((c) => c.id === id)?.name ?? id;
  const roleName = (id: string) => discord?.roles.find((r) => r.id === id)?.name ?? id;

  const q = norm(query.trim());
  const matched = useMemo(() => (rules ?? []).filter((r) =>
    !q || norm(`${r.name} ${eventLabel[r.event] ?? r.event}`).includes(q)), [rules, q, eventLabel]);
  const pages = Math.max(1, Math.ceil(matched.length / PER_PAGE));
  const current = Math.min(page, pages);
  const shown = matched.slice((current - 1) * PER_PAGE, current * PER_PAGE);
  const first = matched.length ? (current - 1) * PER_PAGE + 1 : 0;
  const last = Math.min(matched.length, current * PER_PAGE);

  function destinations(r: AlertRule): { text: string; kind: "channel" | "role" | "dm" }[] {
    const out: { text: string; kind: "channel" | "role" | "dm" }[] = [];
    if (r.channel_id) out.push({ text: `#${channelName(r.channel_id)}`, kind: "channel" });
    r.role_ids.forEach((id) => out.push({ text: `@${roleName(id)}`, kind: "role" }));
    if (r.mention_user_ids.length) out.push({ text: `${r.mention_user_ids.length} ${r.mention_user_ids.length === 1 ? "pessoa marcada" : "pessoas marcadas"}`, kind: "dm" });
    if (r.dm_requester) out.push({ text: "DM de quem pediu", kind: "dm" });
    if (r.dm_actor) out.push({ text: "DM de quem fez", kind: "dm" });
    if (r.user_ids.length) out.push({ text: `DM para ${r.user_ids.length} ${r.user_ids.length === 1 ? "pessoa" : "pessoas"}`, kind: "dm" });
    return out;
  }

  function toggle(r: AlertRule, enabled: boolean) {
    setError(null);
    setNotice(null);
    api.setAlertRuleEnabled(r.id, enabled)
      .then((saved) => setRules((cur) => (cur ?? []).map((x) => (x.id === saved.id ? saved : x))))
      .catch((e: Error) => setError(e.message));
  }

  function saved(rule: AlertRule) {
    setRules((cur) => {
      const list = cur ?? [];
      const next = list.some((x) => x.id === rule.id) ? list.map((x) => (x.id === rule.id ? rule : x)) : [...list, rule];
      return next.sort((a, b) => a.name.localeCompare(b.name, "pt-BR"));
    });
    setEditing(null);
    setError(null);
    setNotice(`Regra “${rule.name}” salva.`);
  }

  function deleted(rule: AlertRule) {
    setRules((cur) => (cur ?? []).filter((x) => x.id !== rule.id));
    setEditing(null);
    setNotice(`Regra “${rule.name}” excluída.`);
  }

  if (editing && catalog && discord) {
    return (
      <RuleEditor key={editing === "new" ? "new" : editing.id} rule={editing === "new" ? null : editing} catalog={catalog}
        discord={discord} onClose={() => setEditing(null)} onSaved={saved} onDeleted={deleted} />
    );
  }

  const ready = !!(rules && catalog && discord);
  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <div className="stack" style={{ gap: 4 }}>
          <h1>Gestão</h1>
          <span className="muted small">
            {rules ? `${matched.length} ${matched.length === 1 ? "regra" : "regras"}` : "Carregando…"}{q && ` com “${query.trim()}”`}
          </span>
        </div>
        <div className="row" style={{ gap: 12, alignItems: "flex-end" }}>
          <label className="gestao-search">
            Buscar regra
            <input type="search" placeholder="nome ou evento" value={query}
              onChange={(e) => { setQuery(e.target.value); setPage(1); }} />
          </label>
          <button type="button" className="primary" disabled={!ready} onClick={() => setEditing("new")}>Nova regra</button>
        </div>
      </div>

      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}
      {discord && !discord.configured && !discord.error && (
        <div className="alert warn" role="status">O bot do Discord não está configurado neste hub: as regras ficam salvas, mas nada é enviado.</div>
      )}
      {discord?.error && <div className="alert warn" role="status">{discord.error}</div>}

      <div className="panel gestao-table alert-rules">
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Regra</th>
                <th scope="col">Evento</th>
                <th scope="col">Destinos</th>
                <th scope="col">Layout</th>
                <th scope="col" className="c">Ativa</th>
                <th scope="col"><span className="sr-only">Ações</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.id} className={r.enabled ? undefined : "inactive"}>
                  <td>
                    <div className="who-cell">
                      <span className="rule-bar" aria-hidden="true" style={{ background: r.template.color === null ? "var(--line)" : hex(r.template.color) }} />
                      <span className="stack" style={{ gap: 0 }}>
                        <span>{r.name}</span>
                        {r.seed_key && <span className="small muted">padrão do hub</span>}
                      </span>
                    </div>
                  </td>
                  <td>{eventLabel[r.event] ?? r.event}</td>
                  <td>
                    <div className="row" style={{ gap: 6 }}>
                      {destinations(r).map((d, i) => <span key={i} className={`dest ${d.kind}`}>{d.text}</span>)}
                      {!destinations(r).length && <span className="muted small">sem destino</span>}
                    </div>
                  </td>
                  <td className="muted">{r.template.layout === "v2" ? "Novo" : "Antigo"}</td>
                  <td className="c"><Switch checked={r.enabled} label={`Ativa: ${r.name}`} onChange={(v) => toggle(r, v)} /></td>
                  <td><button type="button" aria-label={`Editar ${r.name}`} onClick={() => setEditing(r)}>Editar</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          {ready && !matched.length && (
            <p className="muted empty">{q ? `Nenhuma regra com “${query.trim()}”.` : "Nenhuma regra ainda. Crie a primeira em “Nova regra”."}</p>
          )}
        </div>
        {matched.length > 0 && (
          <div className="pager">
            <span className="muted small">{first}–{last} de {matched.length}</span>
            <nav aria-label="Paginação" className="row" style={{ gap: 6 }}>
              <button type="button" disabled={current <= 1} onClick={() => setPage(current - 1)}>Anterior</button>
              {Array.from({ length: pages }, (_, i) => i + 1).map((n) => (
                <button key={n} type="button" className={n === current ? "current" : undefined}
                  aria-current={n === current ? "page" : undefined} onClick={() => setPage(n)}>{n}</button>
              ))}
              <button type="button" disabled={current >= pages} onClick={() => setPage(current + 1)}>Próxima</button>
            </nav>
          </div>
        )}
      </div>
    </section>
  );
}
