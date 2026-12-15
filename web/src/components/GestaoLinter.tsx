import { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { useUnsaved } from "../unsaved";
import { HouseRuleEditor } from "./HouseRuleEditor";
import { TARGET_LABEL, kindsOf } from "../lint";
import type { HouseRule, HouseRuleKind, HouseRuleTarget, LintLevel, LintRules } from "../types";

const OBJECTS: { name: string; targets: HouseRuleTarget[] }[] = [
  { name: "Tabela", targets: ["table"] },
  { name: "Coluna", targets: ["column"] },
  { name: "Índice", targets: ["index"] },
  { name: "Constraint", targets: ["primary_key", "foreign_key", "unique", "check"] },
  { name: "View", targets: ["view"] },
  { name: "Function", targets: ["function", "trigger_function"] },
  { name: "Procedure", targets: ["procedure"] },
  { name: "Trigger", targets: ["trigger"] },
  { name: "Outros", targets: ["any", "schema", "sequence", "type"] },
];
const KINDS: { kind: HouseRuleKind; title: string; hint: string }[] = [
  { kind: "name", title: "Nome", hint: "O nome inteiro precisa seguir o padrão." },
  { kind: "require", title: "Precisa ter", hint: "Blocos e cláusulas obrigatórios no comando." },
  { kind: "forbid", title: "Não pode ter", hint: "Trechos que o linter acusa." },
];
const LEVELS: { level: LintLevel; label: string }[] = [
  { level: "off", label: "Desligada" }, { level: "warning", label: "Aviso" }, { level: "error", label: "Erro" },
];
const LOCKED = "Esta regra não aceita este nível.";

function LevelPicker({ name, value, saved, levels, onChange }: {
  name: string; value: LintLevel; saved: LintLevel; levels?: LintLevel[]; onChange: (l: LintLevel) => void;
}) {
  return (
    <div className={`lint-level${value !== saved ? " changed" : ""}`} role="group" aria-label={`Nível de ${name}`}>
      {LEVELS.map((l) => {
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
 * Linter: os padrões da casa, por objeto, e as regras prontas do Squawk. Os níveis se acumulam nas duas subabas e vão
 * juntos no Salvar; criar, mudar e apagar uma regra da casa vale na hora.
 */
export function GestaoLinter() {
  const [rules, setRules] = useState<LintRules | null>(null);
  const [view, setView] = useState<"house" | "builtin">("house");
  const [object, setObject] = useState(OBJECTS[0].name);
  const [drafts, setDrafts] = useState<Record<string, LintLevel>>({});
  const [editing, setEditing] = useState<{ rule: HouseRule | null; target: HouseRuleTarget; kind: HouseRuleKind } | null>(null);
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

  if (editing) {
    return <HouseRuleEditor rule={editing.rule} target={editing.target} kind={editing.kind} onDirty={setEditorDirty} onClose={closeEditor} />;
  }

  const current = OBJECTS.find((o) => o.name === object)!;
  const houseOf = (targets: HouseRuleTarget[]) => (rules?.house ?? []).filter((r) => targets.includes(r.target));
  const open = (kind: HouseRuleKind, rule: HouseRule | null = null) => {
    setNotice(null);
    setEditing({ rule, kind, target: rule?.target ?? current.targets.find((t) => kindsOf(t).includes(kind))! });
  };
  const q = query.trim().toLowerCase();
  const builtin = (rules?.builtin ?? []).filter((r) => !q || `${r.key} ${r.title}`.toLowerCase().includes(q));
  const groups = [...new Set(builtin.map((r) => r.group))];

  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <div className="stack" style={{ gap: 4 }}>
          <h1>Linter</h1>
          <span className="muted small">Erro reprova o check. Aviso só aparece para o DBA.</span>
        </div>
        {view === "house"
          ? <button type="button" className="primary" disabled={!rules} onClick={() => open(kindsOf(current.targets[0])[0])}>Nova regra</button>
          : (
            <label className="gestao-search">Buscar regra
              <input type="search" placeholder="índice, drop, varchar" value={query} onChange={(e) => setQuery(e.target.value)} />
            </label>
          )}
      </div>

      <div className="row lint-views" style={{ gap: 4 }}>
        <button type="button" aria-pressed={view === "house"} onClick={() => setView("house")}>Padrões da casa</button>
        <button type="button" aria-pressed={view === "builtin"} onClick={() => setView("builtin")}>Regras do Squawk</button>
      </div>

      {error && <div className="alert bad" role="alert">{error}</div>}
      {notice && <div className="alert ok" role="status">{notice}</div>}
      {!rules && !error && <p className="muted">Carregando…</p>}

      {rules && view === "house" && (
        <div className="lint-house">
          <nav className="panel lint-objects" aria-label="Objetos">
            {OBJECTS.map((o) => {
              const all = houseOf(o.targets);
              const on = all.filter((r) => (drafts[r.key] ?? r.level) !== "off").length;
              return (
                <button key={o.name} type="button" aria-pressed={o.name === object} onClick={() => setObject(o.name)}>
                  <span>{o.name}</span>
                  <span className="small" title={`${on} de ${all.length} ligadas`}>{on}/{all.length}</span>
                </button>
              );
            })}
          </nav>
          <div className="stack" style={{ gap: 16, minWidth: 0 }}>
            <h2>{current.name}</h2>
            {KINDS.filter((k) => current.targets.some((t) => kindsOf(t).includes(k.kind))).map((k) => {
              const list = houseOf(current.targets).filter((r) => r.kind === k.kind);
              return (
                <section key={k.kind} className="panel lint-group" aria-label={k.title}>
                  <div className="row spread lint-group-head">
                    <div><h3>{k.title}</h3><span className="muted small">{k.hint}</span></div>
                    <button type="button" aria-label={`Adicionar regra em ${k.title}`} onClick={() => open(k.kind)}>Adicionar</button>
                  </div>
                  {list.map((r) => (
                    <div key={r.key} className="lint-rule" title={changedBy(r)}>
                      <div className="lint-rule-text">
                        <div>
                          <strong>{r.name}</strong>
                          {current.targets.length > 1 && <span className="badge">{TARGET_LABEL[r.target]}</span>}
                        </div>
                        <code>{r.pattern}</code>
                      </div>
                      <LevelPicker name={r.name} value={drafts[r.key] ?? r.level} saved={r.level} onChange={(l) => setLevel(r.key, l)} />
                      <div className="row" style={{ gap: 6 }}>
                        <button type="button" aria-label={`Editar ${r.name}`} onClick={() => open(r.kind, r)}>Editar</button>
                        <button type="button" aria-label={`Apagar ${r.name}`} onClick={() => remove(r)}>Apagar</button>
                      </div>
                    </div>
                  ))}
                  {!list.length && <p className="muted small lint-empty">Nenhuma regra deste tipo.</p>}
                </section>
              );
            })}
          </div>
        </div>
      )}

      {rules && view === "builtin" && groups.map((g) => (
        <section key={g} className="stack" style={{ gap: 8 }}>
          <h2>{g}</h2>
          <div className="panel gestao-table lint-table">
            <div className="table-scroll">
              <table>
                <thead><tr><th scope="col">O que confere</th><th scope="col">Regra</th><th scope="col">Nível</th></tr></thead>
                <tbody>
                  {builtin.filter((r) => r.group === g).map((r) => (
                    <tr key={r.key} title={changedBy(r)}>
                      <td>{r.title}</td>
                      <td><code>{r.key}</code></td>
                      <td><LevelPicker name={r.key} value={drafts[r.key] ?? r.level} saved={r.level} levels={r.levels} onChange={(l) => setLevel(r.key, l)} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </section>
      ))}
      {rules && view === "builtin" && !groups.length && <p className="muted">Nenhuma regra com “{query.trim()}”.</p>}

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
