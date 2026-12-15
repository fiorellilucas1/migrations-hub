import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { KIND_LABEL, TARGET_LABEL, kindsOf, type PatternKind } from "../lint";
import { confirmLeave } from "../unsaved";
import type { HouseRule, HouseRuleKind, HouseRuleTarget, HouseRuleTestResult, LintLevel } from "../types";

const TARGETS = (Object.keys(TARGET_LABEL) as HouseRuleTarget[]).filter((t) => t !== "constraint");
const TABLE_TARGETS: HouseRuleTarget[] = ["column", "index", "primary_key", "foreign_key", "unique", "check", "trigger"];
const FUNCTION = (returns: string, body: string) =>
  `CREATE FUNCTION iam.minha_function()\nRETURNS ${returns} LANGUAGE plpgsql AS $$\nBEGIN\n  ${body}\nEND $$;`;
const TABLE = `CREATE TABLE iam.pedido (
  id bigint NOT NULL,
  member_id bigint,
  total numeric(10,2),
  CONSTRAINT pk_pedido PRIMARY KEY (id),
  CONSTRAINT fk_pedido_member FOREIGN KEY (member_id) REFERENCES iam.member (id),
  CONSTRAINT uq_pedido_member UNIQUE (member_id),
  CONSTRAINT ck_pedido_total CHECK (total >= 0)
);`;
const EXAMPLE: Record<HouseRuleTarget, string> = {
  table: TABLE, column: TABLE, constraint: TABLE, primary_key: TABLE, foreign_key: TABLE, unique: TABLE, check: TABLE,
  index: "CREATE INDEX CONCURRENTLY ix_member_email ON iam.member (email);",
  view: "CREATE VIEW iam.membros_ativos AS\nSELECT * FROM iam.member WHERE active;",
  function: FUNCTION("int", "RETURN 1;"),
  trigger_function: FUNCTION("trigger", "NEW.updated_at := now();\n  RETURN NEW;"),
  procedure: "CREATE PROCEDURE iam.limpar()\nLANGUAGE sql AS $$\n  DELETE FROM iam.sessao;\n$$;",
  trigger: "CREATE TRIGGER atualiza_member\nBEFORE UPDATE ON iam.member\nFOR EACH ROW EXECUTE FUNCTION iam.set_updated_at();",
  schema: "CREATE SCHEMA vendas;", sequence: "CREATE SEQUENCE iam.pedido_numero;",
  type: "CREATE TYPE iam.status_pedido AS ENUM ('novo', 'pago');",
  any: "GRANT SELECT ON iam.member TO PUBLIC;",
};

type PatternForm = { name: string; target: HouseRuleTarget; kind: PatternKind; pattern: string; message: string; level: LintLevel };

/** A saída de emergência: criar ou mudar uma regra de expressão regular, com o teste num SQL de exemplo enquanto se digita (o mesmo motor do check). */
export function HouseRuleEditor({ rule, target, kind, onDirty, onClose }: {
  rule: HouseRule | null; target: HouseRuleTarget; kind: HouseRuleKind;
  onDirty: (dirty: boolean) => void; onClose: (saved?: HouseRule) => void;
}) {
  const initial: PatternForm = rule
    ? { name: rule.name, target: rule.target, kind: rule.kind as PatternKind, pattern: rule.pattern, message: rule.message, level: rule.level }
    : { name: "", target, kind: kindsOf(target).includes(kind as PatternKind) ? kind as PatternKind : kindsOf(target)[0], pattern: "", message: "", level: "warning" };
  const [form, setForm] = useState(initial);
  const [sql, setSql] = useState(EXAMPLE[initial.target]);
  const [result, setResult] = useState<HouseRuleTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const first = useRef(JSON.stringify(initial));
  const dirty = JSON.stringify(form) !== first.current;
  useEffect(() => { onDirty(dirty); }, [dirty, onDirty]);

  const { target: t, kind: k, pattern, message, level } = form;
  useEffect(() => {
    setResult(null);
    setTestError(null);
    if (!pattern || !sql.trim()) return;
    let live = true;
    const timer = setTimeout(() => {
      api.testHouseRule({ name: form.name.trim() || "Regra", target: t, kind: k, pattern, message, level }, sql)
        .then((r) => { if (live) setResult(r); })
        .catch((e) => { if (live) setTestError(e.message); });
    }, 350);
    return () => { live = false; clearTimeout(timer); };
  }, [form.name, t, k, pattern, message, level, sql]);

  const edit = (next: Partial<PatternForm>) => setForm((f) => ({ ...f, ...next }));
  function pickTarget(next: HouseRuleTarget) {
    if (sql === EXAMPLE[form.target]) setSql(EXAMPLE[next]);   // só troca o exemplo, não o SQL da pessoa
    edit({ target: next, kind: kindsOf(next).includes(form.kind) ? form.kind : kindsOf(next)[0] });
  }

  async function save() {
    setSaving(true);
    try { onClose(rule ? await api.updateHouseRule(rule.key, form) : await api.createHouseRule(form)); }
    catch (e) { setError((e as Error).message); setSaving(false); }
  }

  const ready = !!form.name.trim() && !!pattern;
  return (
    <section className="stack gestao" style={{ gap: 16 }}>
      <div className="row spread gestao-head">
        <h1>{rule ? "Editar expressão" : "Nova regra por expressão"}</h1>
        <button type="button" onClick={() => { if (confirmLeave()) onClose(); }}>Voltar para o Linter</button>
      </div>
      {error && <div className="alert bad" role="alert">{error}</div>}
      <div className="lint-editor">
        <form className="panel" onSubmit={(e) => { e.preventDefault(); if (ready && !saving) save(); }}>
          <label>Nome da regra<input value={form.name} maxLength={80} placeholder="Trigger com prefixo e tabela" onChange={(e) => edit({ name: e.target.value })} /></label>
          <div className="lint-pair">
            <label>Objeto
              <select value={t} onChange={(e) => pickTarget(e.target.value as HouseRuleTarget)}>
                {TARGETS.map((x) => <option key={x} value={x}>{TARGET_LABEL[x]}</option>)}
              </select>
            </label>
            <label>O que confere
              <select value={k} onChange={(e) => edit({ kind: e.target.value as PatternKind })}>
                {kindsOf(t).map((x) => <option key={x} value={x}>{KIND_LABEL[x]}</option>)}
              </select>
            </label>
          </div>
          <label>Padrão (expressão regular)
            <input className="mono" value={pattern} maxLength={500} spellCheck={false}
              placeholder={k === "name" ? "trg_{tabela}_[a-z0-9_]+" : "SET search_path"} onChange={(e) => edit({ pattern: e.target.value })} />
          </label>
          <span className="muted small">
            {k === "name"
              ? <>O nome inteiro precisa bater.{TABLE_TARGETS.includes(t) && <> <code>{"{tabela}"}</code> vira o nome da tabela do objeto.</>}</>
              : "Maiúsculas não importam, e quebra de linha conta como um espaço."}
          </span>
          <label>Mensagem para quem pediu<input value={message} maxLength={300} placeholder="Use trg_, a tabela e o evento." onChange={(e) => edit({ message: e.target.value })} /></label>
          <label>Nível
            <select value={level} onChange={(e) => edit({ level: e.target.value as LintLevel })}>
              <option value="off">Desligada</option>
              <option value="warning">Aviso: aparece para o DBA</option>
              <option value="error">Erro: reprova o check</option>
            </select>
          </label>
          <div className="row" style={{ gap: 8 }}>
            <button type="submit" className="primary" disabled={!ready || saving}>{saving ? "Salvando…" : "Salvar regra"}</button>
            <button type="button" onClick={() => { if (confirmLeave()) onClose(); }}>Cancelar</button>
          </div>
        </form>
        <section className="panel" aria-label="Testar num SQL">
          <label>Testar num SQL<textarea className="mono" rows={12} spellCheck={false} value={sql} onChange={(e) => setSql(e.target.value)} /></label>
          <div role="status">
            {testError ? <div className="alert bad">{testError}</div>
              : !pattern ? <span className="muted small">Preencha o padrão para testar.</span>
              : !result ? <span className="muted small">Testando…</span>
              : !result.matched ? <div className="alert">Este SQL não tem o que conferir: {TARGET_LABEL[t].toLowerCase()}.</div>
              : !result.findings.length ? <div className="alert ok">Passa na regra.</div>
              : result.findings.map((f, i) => (
                <div key={i} className={`alert ${f.level === "error" ? "bad" : "warn"}`}>{f.level === "error" ? "Erro" : "Aviso"}: {f.message}</div>
              ))}
          </div>
        </section>
      </div>
    </section>
  );
}
