import { useCallback, useEffect, useMemo, useState } from "react";
import { SkeletonRows } from "./Skeleton";
import { api } from "../api";
import { useUnsaved } from "../unsaved";
import { HouseRuleEditor } from "./HouseRuleEditor";
import { isPattern, OBJECTS, TARGET_LABEL } from "../lint";
import { GuidedRuleEditor } from "./GuidedRuleEditor";
import { Switch } from "./Switch";
import type { HouseRule, HouseRuleTarget, LintLevel, LintRules } from "../types";

const LEVELS: { level: LintLevel; label: string }[] = [
  { level: "off", label: "Desligada" }, { level: "warning", label: "Aviso" }, { level: "error", label: "Erro" },
];
const LOCKED = "Esta regra não aceita este nível.";

function LevelPicker({ name, value, saved, levels, skipOff = false, onChange }: {
  name: string; value: LintLevel; saved: LintLevel; levels?: LintLevel[]; skipOff?: boolean; onChange: (l: LintLevel) => void;
}) {
  return (
    <div className={`lint-level${value !== saved ? " changed" : ""}`} role="group" aria-label={`Nível de ${name}`}>
      {LEVELS.filter((l) => !skipOff || l.level !== "off").map((l) => {
        const locked = !!levels && !levels.includes(l.level);
        return (
          <button key={l.level} type="button" aria-pressed={value === l.level} className={l.level} disabled={locked}
            title={locked ? LOCKED : undefined} onClick={() => onChange(l.level)}>{l.label}</button>
        );
      })}
    </div>
  );
}

const changedBy = (r: { updated_by_login: string | null; updated_at?: string | null }) =>
  (r.updated_by_login && r.updated_at ? `Mudada por ${r.updated_by_login} em ${new Date(r.updated_at).toLocaleString("pt-BR")}` : undefined);

/**
 * Linter: os padrões da casa, por objeto, e as proteções prontas (as regras do Squawk). Os níveis se acumulam nas duas subabas e vão
 * juntos no Salvar; criar, mudar e apagar uma regra da casa vale na hora.
 */
export function GestaoLinter() {
  const [rules, setRules] = useState<LintRules | null>(null);
  const [view, setView] = useState<"house" | "builtin">("house");
  const [object, setObject] = useState(OBJECTS[0].name);
  const [drafts, setDrafts] = useState<Record<string, LintLevel>>({});
  // `pattern`: o editor de expressão regular; sem ele, o passo a passo.
  const [editing, setEditing] = useState<{ rule: HouseRule | null; pattern: HouseRuleTarget | null } | null>(null);
  const [group, setGroup] = useState<string | null>(null);
  const [editorDirty, setEditorDirty] = useState(false);
  const [query, setQuery] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => {
    api.listLintRules().then((r) => { setRules(r); setError(null); }).catch((e) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  const changes = useMemo(() => {
    const saved = new Map([...(rules?.builtin ?? []), ...(rules?.house ?? [])].map((r) => [r.key, r.level]));
    return Object.entries(drafts).filter(([k, l]) => saved.has(k) && saved.get(k) !== l).map(([key, level]) => ({ key, level }));
  }, [rules, drafts]);
  useUnsaved(changes.length > 0 || editorDirty);

  const setLevel = (key: string, level: LintLevel) => { setNotice(null); setDrafts((d) => ({ ...d, [key]: level })); };
  const forget = (key: string) => setDrafts(({ [key]: _, ...rest }) => rest);

  async function save() {
    setSaving(true);
    try {
      setRules(await api.patchLintLevels(changes));
      setDrafts({});
      setError(null);
      setNotice("Níveis salvos. Valem a partir do próximo check.");
    } catch (e) { setError((e as Error).message); }
    finally { setSaving(false); }
  }

  async function remove(r: HouseRule) {
    if (!window.confirm(`Apagar a regra “${r.name}”? Para só parar de usar, deixe desligada.`)) return;
    try {
      await api.deleteHouseRule(r.key);
      forget(r.key);
      setNotice(`Regra “${r.name}” apagada.`);
      load();
    } catch (e) { setError((e as Error).message); }
  }

  function closeEditor(saved?: HouseRule) {
    setEditing(null);
    setEditorDirty(false);
    if (!saved) return;
    forget(saved.key);
    setObject(OBJECTS.find((o) => o.targets.includes(saved.target))!.name);
    setView("house");
    setNotice(`Regra “${saved.name}” salva. ${saved.level === "off" ? "Ela está desligada." : "Vale a partir do próximo check."}`);
    load();
  }

  if (editing?.pattern) {
    return <HouseRuleEditor rule={editing.rule} target={editing.pattern} kind={editing.rule?.kind ?? "name"} onDirty={setEditorDirty} onClose={closeEditor} />;
  }
  if (editing) {
    return <GuidedRuleEditor rule={editing.rule} object={object} onDirty={setEditorDirty} onClose={closeEditor}
      onPattern={(target) => { setEditorDirty(false); setEditing({ rule: null, pattern: target }); }} />;
  }

  const current = OBJECTS.find((o) => o.name === object)!;
  const houseOf = (targets: HouseRuleTarget[]) => (rules?.house ?? []).filter((r) => targets.includes(r.target));
  const open = (rule: HouseRule | null = null) => { setNotice(null); setEditing({ rule, pattern: rule && isPattern(rule.kind) ? rule.target : null }); };
  const list = houseOf(current.targets);
  const q = query.trim().toLowerCase();
  const groups = [...new Set((rules?.builtin ?? []).map((r) => r.group))];
  const shown = group ?? groups[0];
  const builtin = (rules?.builtin ?? []).filter((r) => (q ? `${r.key} ${r.title}`.toLowerCase().includes(q) : r.group === shown));

  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <div className="stack" style={{ gap: 4 }}>
          <h1>Linter</h1>
          <span className="muted small">Erro reprova o check. Aviso só aparece para o DBA.</span>
        </div>
        {view === "house"
          ? <button type="button" className="primary" disabled={!rules} onClick={() => open()}>Nova regra</button>
          : (
            <label className="gestao-search">Buscar regra
              <input type="search" placeholder="índice, drop, varchar" value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
          )}
      </div>

      <div className="row lint-views" style={{ gap: 4 }}>
        <button type="button" aria-pressed={view === "house"} onClick={() => { setView("house"); setNotice(null); }}>Padrões da casa</button>
        <button type="button" aria-pressed={view === "builtin"} onClick={() => { setView("builtin"); setNotice(null); }}>Proteções prontas</button>
      </div>

      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}
      {!rules && !error && <SkeletonRows rows={6} />}

      {rules && view === "house" && (
        <div key="house" className="lint-house swap-in">
          <nav className="panel lint-objects" aria-label="Objetos">
            {OBJECTS.map((o) => {
              const all = houseOf(o.targets);
              const on = all.filter((r) => (drafts[r.key] ?? r.level) !== "off").length;
              return (
                <button key={o.name} type="button" aria-pressed={o.name === object} onClick={() => { setObject(o.name); setNotice(null); }}>
                  <span>{o.name}</span>
                  <span className="small" title={`${on} de ${all.length} ligadas`}>{on}/{all.length}</span>
                </button>
              );
            })}
          </nav>
          <div key={current.name} className="stack swap-in" style={{ gap: 16, minWidth: 0 }}>
            <h2>{current.name}</h2>
            <section className="panel lint-group" aria-label={`Regras de ${current.name}`}>
              {list.map((r) => (
                <div key={r.key} className="lint-rule" title={changedBy(r)}>
                  <div className="lint-rule-text">
                    <strong>{r.name}</strong>
                    {isPattern(r.kind) && <div className="small muted">Expressão em {TARGET_LABEL[r.target].toLowerCase()}: <code>{r.pattern}</code></div>}
                  </div>
                  <LevelPicker name={r.name} value={drafts[r.key] ?? r.level} saved={r.level} onChange={(l) => setLevel(r.key, l)} />
                  <div className="row" style={{ gap: 6 }}>
                    <button type="button" aria-label={`Editar ${r.name}`} onClick={() => open(r)}>Editar</button>
                    <button type="button" aria-label={`Apagar ${r.name}`} onClick={() => remove(r)}>Apagar</button>
                  </div>
                </div>
              ))}
              {!list.length && <p className="muted lint-empty">Nenhuma regra ainda. Comece em “Nova regra”.</p>}
            </section>
          </div>
        </div>
      )}

      {rules && view === "builtin" && (
        <div key="builtin" className="lint-house swap-in">
          <nav className="panel lint-objects" aria-label="Grupos">
            {groups.map((g) => {
              const all = rules.builtin.filter((r) => r.group === g);
              return (
                <button key={g} type="button" aria-pressed={!q && g === shown} onClick={() => { setGroup(g); setQuery(""); }}>
                  <span>{g}</span><span className="small">{all.filter((r) => (drafts[r.key] ?? r.level) !== "off").length}/{all.length}</span>
                </button>
              );
            })}
          </nav>
          <div key={q ? "busca" : shown} className="stack swap-in" style={{ gap: 16, minWidth: 0 }}>
            <h2>{q ? `${builtin.length} ${builtin.length === 1 ? "encontrada" : "encontradas"}` : shown}</h2>
            <section className="panel lint-group" aria-label="Proteções">
              {builtin.map((r) => {
                const value = drafts[r.key] ?? r.level, on = value !== "off", [what, ...why] = r.title.split(": ");
                const back = r.level !== "off" ? r.level : r.default_level !== "off" ? r.default_level : "warning";
                return (
                  <div key={r.key} className="lint-rule" title={changedBy(r)}>
                    <Switch checked={on} label={`${what} (${r.key})`} changed={value !== r.level} disabled={!r.levels.includes("off")}
                      title={r.levels.includes("off") ? undefined : "Esta não desliga."} onChange={(v) => setLevel(r.key, v ? back : "off")} />
                    <div className="lint-rule-text"><strong className={on ? undefined : "muted"}>{what}</strong>
                      {why.length > 0 && <div className="small muted">{why.join(": ")}</div>}</div>
                    <code className="muted lint-code">{r.key}</code>
                    {on && <LevelPicker name={r.key} value={value} saved={r.level} levels={r.levels} skipOff onChange={(l) => setLevel(r.key, l)} />}
                  </div>
                );
              })}
              {!builtin.length && <p className="muted lint-empty">Nenhuma proteção com “{query.trim()}”.</p>}
            </section>
          </div>
        </div>
      )}

      <div className={`savebar${changes.length ? " dirty" : ""}`}>
        <span role="status">{changes.length ? `${changes.length} ${changes.length === 1 ? "nível não salvo" : "níveis não salvos"}` : "Tudo salvo"}</span>
        <div className="row" style={{ gap: 8 }}>
          <button type="button" disabled={!changes.length || saving} onClick={() => { setDrafts({}); setNotice(null); }}>Descartar</button>
          <button type="button" className="primary" disabled={!changes.length || saving} onClick={save}>{saving ? "Salvando…" : "Salvar alterações"}</button>
        </div>
      </div>
      <span className="muted small">Toda alteração fica registrada com quem mudou e quando. Os checks já feitos não mudam.</span>
    </section>
  );
}
