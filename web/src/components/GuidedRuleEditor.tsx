import { useEffect, useMemo, useRef, useState } from "react";
import { SqlPre } from "./Code";
import { api } from "../api";
import { CHECKS, ITEM_LABEL, OBJECTS, WITH_TABLE, type Check, type Params } from "../lint";
import { confirmLeave } from "../unsaved";
import type { HouseRule, HouseRuleExample, HouseRuleTarget, HouseRuleTestResult, LintLevel } from "../types";

const checksOf = (object: string) => CHECKS.filter((c) => OBJECTS.find((o) => o.name === object)!.targets.includes(c.target));
const same = (a: Check, b: { target: string; kind: string }) => a.target === b.target && a.kind === b.kind;
/** A lista que a conferência usa (colunas, tipos ou itens), quando ela é uma lista. */
const LIST = { columns: "columns", no_types: "types", blocks: "items", no_blocks: "items" } as const;
const listKey = (kind: string) => (kind in LIST ? LIST[kind as keyof typeof LIST] : null);

/**
 * Nova regra, passo a passo, sem código (o modo guiado do linter): o objeto, o que conferir e os campos dessa
 * conferência. Ao lado, a regra em português e um SQL que passa e um que ela acusa, conferidos pelo motor do check.
 */
export function GuidedRuleEditor({ rule, object: start, onDirty, onClose, onPattern }: {
  rule: HouseRule | null; object: string;
  onDirty: (dirty: boolean) => void; onClose: (saved?: HouseRule) => void;
  onPattern: (target: HouseRuleTarget) => void;   // "escrever uma expressão": o editor de regex
}) {
  const [object, setObject] = useState(start);
  const [check, setCheck] = useState<Check>(() => (rule && CHECKS.find((c) => same(c, rule))) || checksOf(start)[0]);
  // Cada conferência guarda o que foi preenchido: ir olhar outra e voltar não apaga nada.
  const [filled, setFilled] = useState<Record<string, Params>>(() => (rule ? { [`${rule.target}/${rule.kind}`]: (rule.params ?? {}) as Params } : {}));
  const [level, setLevel] = useState<LintLevel>(rule?.level ?? "warning");
  const [example, setExample] = useState<HouseRuleExample | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const id = `${check.target}/${check.kind}`;
  const params = filled[id] ?? check.start;
  const body = useMemo(() => ({ target: check.target, kind: check.kind, params: params as Record<string, unknown> }), [check, params]);
  const key = JSON.stringify(body);

  const first = useRef(JSON.stringify([key, level]));
  const dirty = JSON.stringify([key, level]) !== first.current;
  useEffect(() => { onDirty(dirty); }, [dirty, onDirty]);

  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      api.exampleHouseRule(body.target, body.kind, body.params)
        .then((e) => { if (live) { setExample(e); setProblem(null); } })
        .catch((e) => { if (live) { setExample(null); setProblem((e as Error).message); } });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps

  const change = (p: Params) => setFilled((f) => ({ ...f, [id]: { ...params, ...p } }));
  const pickObject = (name: string) => { setObject(name); setCheck(checksOf(name)[0]); };

  async function save() {
    setSaving(true);
    const send = { ...body, level, message: rule?.message ?? "" };
    try { onClose(rule ? await api.updateHouseRule(rule.key, send) : await api.createHouseRule(send)); }
    catch (e) { setError((e as Error).message); setSaving(false); }
  }

  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <div className="stack" style={{ gap: 4 }}><h1>{rule ? "Editar regra" : "Nova regra"}</h1><span className="muted">Escolha o objeto e o que ele precisa cumprir</span></div>
        <button type="button" onClick={() => { if (confirmLeave()) onClose(); }}>Voltar para o Linter</button>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      <div className="rule-steps">
        <nav className="panel lint-objects" aria-label="Objetos">
          {OBJECTS.map((o) => <button key={o.name} type="button" aria-pressed={o.name === object} onClick={() => pickObject(o.name)}>{o.name}</button>)}
        </nav>

        <section className="panel" aria-label="O que conferir">
          <h2 style={{ margin: 0 }}>O que conferir</h2>
          <div className="rule-options" role="group" aria-label={`Conferências de ${object}`}>
            {checksOf(object).map((c) => (
              <button key={`${c.target}/${c.kind}`} type="button" className="rule-option" aria-pressed={c === check || same(c, check)} onClick={() => setCheck(c)}>
                <i aria-hidden="true" />{c.title}
              </button>
            ))}
          </div>
          {Object.keys(check.start).length > 0 && (
            <div className="rule-fields"><strong>{check.title}</strong><Fields key={id} check={check} params={params} onChange={change} /></div>
          )}
          {check.note && <span className="muted small">{check.note}</span>}
          <span className="muted small">Precisa de algo que não está aqui?{" "}
            <button type="button" className="linklike" onClick={() => { if (confirmLeave()) onPattern(check.target === "constraint" ? "check" : check.target); }}>Escrever uma expressão</button></span>
        </section>

        <aside className="panel" aria-label="Sua regra">
          <span className="eyebrow">Sua regra</span>
          <div className="stack" style={{ gap: 12 }} role="status">
            {problem ? <div className="alert warn">{problem}</div> : <strong className="rule-sentence">{example?.name ?? "…"}</strong>}
            {example?.ok && example.bad && (
              <>
                <div className="rule-example"><p className="ok-text">Passa</p><SqlPre sql={example.ok} /></div>
                <div className="rule-example"><p className="bad-text">Acusa</p><SqlPre sql={example.bad} /><p className="rule-why">{example.why}</p></div>
              </>
            )}
            {example && !example.ok && <span className="muted small">O hub não conseguiu montar um exemplo. Teste num SQL seu, abaixo.</span>}
          </div>
          <TrySql body={body} ready={!problem} />
          <label>Quando acusar
            <select value={level} onChange={(e) => setLevel(e.target.value as LintLevel)}>
              <option value="off">Desligada</option>
              <option value="warning">Aviso: aparece para o DBA</option>
              <option value="error">Erro: reprova o check</option>
            </select>
          </label>
          <button type="button" className="primary block" disabled={saving || !!problem || !example} onClick={save}>{saving ? "Salvando…" : "Salvar regra"}</button>
        </aside>
      </div>
    </section>
  );
}

function Fields({ check, params, onChange }: { check: Check; params: Params; onChange: (p: Params) => void }) {
  const list = listKey(check.kind);
  if (list) {
    return <Chips label={check.title} values={params[list] ?? []} suggest={check.suggest ?? []} onChange={(xs) => onChange({ [list]: xs })}
      lower={list !== "items"} placeholder={{ columns: "outra coluna", types: "outro tipo", items: "outro texto" }[list]} />;
  }
  if (check.kind === "type_by_name") {
    return (
      <div className="rule-pair">
        <label>Nome terminado em<input className="mono" value={params.suffix ?? ""} maxLength={40} onChange={(e) => onChange({ suffix: e.target.value.toLowerCase().trim() })} /></label>
        <label>É do tipo<input className="mono" value={params.type ?? ""} maxLength={63} onChange={(e) => onChange({ type: e.target.value })} /></label>
      </div>
    );
  }
  return (
    <div className="stack" style={{ gap: 12 }}>
      <span className="muted small">Começa com (nenhum: só minúsculas, números e _)</span>
      <Chips label="Começo do nome" values={params.prefixes ?? []} suggest={[]} onChange={(prefixes) => onChange({ prefixes })} lower
        placeholder="prefixo" show={(p) => `${p}_`} clean={(x) => x.replace(/_+$/, "")} />
      {WITH_TABLE.includes(check.target) && (
        <label className="inline"><input type="checkbox" checked={!!params.with_table} onChange={(e) => onChange({ with_table: e.target.checked })} /> Depois vem o nome da tabela</label>
      )}
    </div>
  );
}

/** Uma lista em etiquetas: tira no ×, põe nas sugestões ou escrevendo e apertando Enter (ou ao sair do campo). */
function Chips({ label, values, suggest, onChange, placeholder, lower = false, show = (x) => ITEM_LABEL[x] ?? x, clean = (x) => x }: {
  label: string; values: string[]; suggest: string[]; onChange: (xs: string[]) => void; placeholder: string; lower?: boolean;
  show?: (x: string) => string; clean?: (x: string) => string;
}) {
  const [text, setText] = useState("");
  const add = (raw: string) => {
    const x = clean((lower ? raw.toLowerCase() : raw).trim());
    setText("");
    if (x && !values.some((v) => v.toLowerCase() === x.toLowerCase())) onChange([...values, x]);
  };
  return (
    <div className="rule-chips" role="group" aria-label={label}>
      {values.map((v) => (
        <span key={v} className="rule-chip">{show(v)}<button type="button" aria-label={`Tirar ${show(v)}`} onClick={() => onChange(values.filter((x) => x !== v))}>×</button></span>
      ))}
      {suggest.filter((s) => !values.includes(s)).map((s) => <button key={s} type="button" className="rule-suggest" onClick={() => add(s)}>+ {show(s)}</button>)}
      <input aria-label={`Adicionar em ${label}`} placeholder={placeholder} value={text} maxLength={100} onChange={(e) => setText(e.target.value)}
        onBlur={() => { if (text.trim()) add(text); }} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); add(text); } }} />
    </div>
  );
}

/** Testar num SQL de verdade, antes de ligar: fica fechado, porque os exemplos já respondem quase sempre. */
function TrySql({ body, ready }: { body: { target: HouseRuleTarget; kind: Check["kind"]; params: Record<string, unknown> }; ready: boolean }) {
  const [sql, setSql] = useState("");
  const [result, setResult] = useState<HouseRuleTestResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = JSON.stringify(body);
  useEffect(() => {
    setResult(null); setError(null);
    if (!sql.trim() || !ready) return;
    let live = true;
    const t = setTimeout(() => {
      api.testHouseRule({ ...body, level: "warning", message: "" }, sql).then((r) => { if (live) setResult(r); }).catch((e) => { if (live) setError((e as Error).message); });
    }, 350);
    return () => { live = false; clearTimeout(t); };
  }, [key, sql, ready]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <details>
      <summary className="muted">Testar num SQL seu</summary>
      <div className="stack" style={{ gap: 8, marginTop: 8 }}>
        <textarea aria-label="SQL para testar" rows={6} spellCheck={false} value={sql} onChange={(e) => setSql(e.target.value)} />
        <div role="status">
          {error ? <div className="alert bad small">{error}</div> : !result ? null
            : !result.matched ? <span className="muted small">Este SQL não tem o que essa regra confere.</span>
            : !result.findings.length ? <div className="alert ok small">Passa na regra.</div>
            : result.findings.map((f, i) => <div key={i} className="alert warn small">{f.message}</div>)}
        </div>
      </div>
    </details>
  );
}
