import { useState } from "react";
import { followsStandards, suggestName, type Standard } from "../../standards";
import type { ColumnDef, GuidedOp } from "../../types";
import { newColumn, opDef, type Field } from "./catalog";
import { DefaultInput, isSerial, keepDefault, TypeSelect } from "./ColumnType";

/** Opções vindas do schema do escopo: as colunas da tabela e as tabelas (para a chave estrangeira). */
export type SchemaOptions = { columns?: string[]; tables?: string[]; columnsOf?: (table: string) => string[]; columnType?: string | null };

/**
 * Editor dos campos de uma operação. `hide` esconde campos já escolhidos na navegação (tabela, coluna).
 * Com `options`, as listas de colunas viram caixas de seleção e a tabela referenciada vira um select.
 */
export function OpEditor({ op, index, onChange, hide = [], options, schemaLock, standards = [] }: {
  op: GuidedOp; index: number; onChange: (o: GuidedOp) => void; hide?: string[]; options?: SchemaOptions;
  schemaLock?: string;
  standards?: Standard[];  // as regras de nome do time: o nome do índice e das restrições já sai no padrão
}) {
  const n = index + 1;
  // Criar tabela ou sequência num schema escolhido na navegação: o schema é um prefixo travado do nome; apagar o
  // nome não muda o schema, e um ponto digitado no nome é ignorado.
  const locked = (field: "table" | "sequence", value: string, set: (v: string) => void) => {
    const name = value.startsWith(`${schemaLock}.`) ? value.slice(schemaLock!.length + 1) : value;
    return (
      <label className="schema-name">{field === "table" ? "Nome da tabela" : "Nome da sequência"}
        <span className="prefixed">
          <input aria-label={`Schema da operação ${n}`} value={`${schemaLock}.`} size={schemaLock!.length + 1} disabled />
          <input aria-label={`${field === "table" ? "Tabela" : "Sequência"} da operação ${n}`} value={name}
            placeholder={field === "table" ? "nome_da_tabela" : "nome_seq"}
            onChange={(e) => set(`${schemaLock}.${e.target.value.replace(/\./g, "")}`)} />
        </span>
      </label>
    );
  };
  if (op.type === "create_table" || op.type === "add_column") {
    const isTable = op.type === "create_table";
    const columns = isTable ? op.columns : [op.column];
    const setColumns = (cs: ColumnDef[]) => onChange(isTable ? { ...op, columns: cs } : { ...op, column: cs[0] });
    const setCol = (i: number, patch: Partial<ColumnDef>) => setColumns(columns.map((c, j) => (j === i ? { ...c, ...patch } : c)));
    const has = (name: string) => columns.some((c) => c.name === name);
    const timestamps = (["created_at", "updated_at"] as const).filter((x) => !has(x))
      .map((name) => ({ ...newColumn(), name, data_type: "timestamptz", nullable: false, default: "now()" }));
    return (
      <div className="stack">
        {schemaLock && isTable && locked("table", op.table, (t) => onChange({ ...op, table: t }))}
        {!hide.includes("table") && !schemaLock && (
          <label>Tabela (schema.tabela)
            <input aria-label={`Tabela da operação ${n}`} value={op.table} placeholder="iam.member" onChange={(e) => onChange({ ...op, table: e.target.value })} />
          </label>
        )}
        <table className="col-grid">
          <thead><tr>
            <th>Coluna</th><th>Tipo</th><th className="center">Obrigatória</th>{isTable && <th className="center">PK</th>}<th>Default</th><th />
          </tr></thead>
          <tbody>
            {columns.map((c, i) => (
              <tr key={i}>
                <td><input aria-label="Nome da coluna" value={c.name} placeholder="nome" onChange={(e) => setCol(i, { name: e.target.value })} /></td>
                <td><TypeSelect bare value={c.data_type}
                  onChange={(t) => setCol(i, isSerial(t) ? { data_type: t, default: null, nullable: false } : { data_type: t, default: keepDefault(c.data_type, t, c.default) })} /></td>
                <td className="center"><input type="checkbox" aria-label="Obrigatória (NOT NULL)" checked={!c.nullable || c.primary_key || isSerial(c.data_type)}
                  disabled={c.primary_key || isSerial(c.data_type)}
                  title={c.primary_key ? "chave primária é sempre obrigatória" : isSerial(c.data_type) ? "serial é sempre obrigatória" : undefined}
                  onChange={(e) => setCol(i, { nullable: !e.target.checked })} /></td>
                {isTable && <td className="center"><input type="checkbox" aria-label="Chave primária" checked={c.primary_key}
                  onChange={(e) => setCol(i, { primary_key: e.target.checked, ...(e.target.checked ? { nullable: false } : {}) })} /></td>}
                <td><DefaultInput bare type={c.data_type} value={c.default ?? null} onChange={(d) => setCol(i, { default: d })} /></td>
                <td>{isTable && columns.length > 1 && (
                  <button type="button" className="icon" aria-label={`Remover coluna ${c.name || i + 1}`} onClick={() => setColumns(columns.filter((_, j) => j !== i))}>✕</button>
                )}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {isTable && (
          <div className="row">
            <button type="button" className="sb-new" onClick={() => setColumns([...columns, newColumn()])}>+ Coluna</button>
            <button type="button" disabled={!timestamps.length} onClick={() => setColumns([...columns, ...timestamps])}>+ created_at / updated_at</button>
          </div>
        )}
      </div>
    );
  }
  const def = opDef(op.type)!;
  const o = op as any;
  const set = (key: string, value: unknown) => onChange({ ...o, [key]: value });
  const optionsFor = (f: Field): string[] | undefined => {
    if (!options) return undefined;
    if (f.key === "columns") return options.columns;
    if (f.key === "references_table") return options.tables;
    if (f.key === "references_columns") return o.references_table ? options.columnsOf?.(o.references_table) : [];
    return undefined;
  };
  if (schemaLock && op.type === "create_sequence") {
    const rest = def.fields.filter((f) => f.key !== "sequence");
    return (
      <div className="field-grid">
        {locked("sequence", o.sequence, (x) => set("sequence", x))}
        {rest.map((f) => <FieldInput key={f.key} f={f} n={n} value={o[f.key]} set={(x) => set(f.key, x)} placeholder={f.placeholder} />)}
      </div>
    );
  }
  return (
    <div className="field-grid">
      {def.fields.filter((f) => !hide.includes(f.key) && !(f.key === "name" && def.suggestName)).map((f) => f.kind === "default" && options?.columnType !== undefined ? (
        <DefaultInput key={f.key} type={options.columnType} value={o.default || null} label={`${f.label} da operação ${n}`}
          onChange={(d) => set("default", d ?? "")} />
      ) : (
        <FieldInput key={f.key} f={f} n={n} value={o[f.key]} choices={optionsFor(f)}
          set={(x) => (f.key === "references_table" ? onChange({ ...o, references_table: x, references_columns: [] }) : set(f.key, x))}
          placeholder={f.placeholder} />
      ))}
      {def.suggestName && <NameField op={op} n={n} standards={standards} set={(x) => set("name", x)} />}
    </div>
  );
}

/** O nome do índice ou da restrição: sai pronto das colunas, no padrão do time. Só digita quem clica em "Mudar nome". */
function NameField({ op, n, standards, set }: { op: GuidedOp; n: number; standards: Standard[]; set: (name: string) => void }) {
  const name = (op as { name?: string }).name ?? "";
  const [typing, setTyping] = useState(!!name);
  const suggestion = suggestName(op, standards);
  const pending = !((op as { columns?: string[] }).columns ?? []).some((c) => c.trim())
    || (op.type === "add_foreign_key" && !op.references_table.trim());
  if (!typing && !name) {
    return (
      <div className="std-name">
        <span className="muted small">Nome</span>
        {pending ? <span className="muted small">sai pronto quando você escolher {op.type === "add_foreign_key" ? "as colunas e a tabela" : "as colunas"}</span> : <code>{suggestion}</code>}
        <button type="button" onClick={() => { setTyping(true); if (!pending) set(suggestion); }}>Mudar nome</button>
      </div>
    );
  }
  const off = !!name.trim() && followsStandards(op, name.trim(), standards) === false;
  return (
    <div className="std-typed">
      <label>Nome<input aria-label={`Nome da operação ${n}`} className={`mono${off ? " std-off" : ""}`} value={name} autoFocus={!name}
        placeholder={suggestion} onChange={(e) => set(e.target.value)} /></label>
      <div className={`std-note${off ? " warning" : ""}`}>
        {off && <span>Fora do padrão do time.</span>}
        {!pending && name !== suggestion && <button type="button" onClick={() => { setTyping(false); set(""); }}>Usar {suggestion}</button>}
      </div>
    </div>
  );
}

function FieldInput({ f, n, value, set, placeholder, choices }: {
  f: Field; n: number; value: any; set: (v: unknown) => void; placeholder?: string; choices?: string[];
}) {
  const aria = f.key === "table" ? `Tabela da operação ${n}` : `${f.label} da operação ${n}`;
  if (f.kind === "bool") return <label className="inline"><input type="checkbox" aria-label={aria} checked={!!value} onChange={(e) => set(e.target.checked)} /> {f.label}</label>;
  if (f.kind === "int") return (
    <label>{f.label}<input type="number" aria-label={aria} value={value ?? ""} onChange={(e) => set(e.target.value === "" ? null : Number(e.target.value))} /></label>
  );
  if (f.kind === "columns" && choices) {
    const selected: string[] = (value ?? []).filter(Boolean);
    const toggle = (c: string) => set(selected.includes(c) ? selected.filter((x) => x !== c) : [...selected, c]);
    return (
      <fieldset className="choices" aria-label={aria}>
        <legend>{f.label}</legend>
        {choices.length ? choices.map((c) => (
          <label key={c} className={`chip mono ${selected.includes(c) ? "on" : ""}`}>
            <input type="checkbox" checked={selected.includes(c)} onChange={() => toggle(c)} />{c}
          </label>
        )) : <span className="muted small">Escolha a tabela antes.</span>}
      </fieldset>
    );
  }
  if (f.kind === "columns") return (
    <label>{f.label}<input aria-label={aria} className="mono" value={(value ?? []).join(", ")} placeholder={placeholder}
      onChange={(e) => set(e.target.value.split(",").map((s) => s.trimStart()))} /></label>
  );
  if (f.kind === "table" && choices) return (
    <label>{f.label}
      <select aria-label={aria} className="mono" value={value ?? ""} onChange={(e) => set(e.target.value)}>
        <option value="">escolha…</option>
        {choices.map((t) => <option key={t} value={t}>{t}</option>)}
      </select>
    </label>
  );
  return <label>{f.label}<input aria-label={aria} className={f.kind === "default" ? "" : "mono"} value={value ?? ""} placeholder={placeholder}
    onChange={(e) => set(e.target.value)} /></label>;
}
