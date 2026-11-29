import { useState, type FormEvent } from "react";
import type { AddColumnOp, ColumnDef, CreateTableOp, GuidedInput, RequestCreate, SqlInput } from "../types";

type Op = CreateTableOp | AddColumnOp;
export type FormValue = { title: string; scope: string; mode: "guided" | "sql"; input: GuidedInput | SqlInput };

const newColumn = (): ColumnDef => ({ name: "", data_type: "", nullable: true, default: null, primary_key: false });
const newOp = (type: Op["type"]): Op =>
  type === "create_table"
    ? { type, table: "", columns: [{ ...newColumn(), name: "id", data_type: "bigint", nullable: false, primary_key: true }] }
    : { type, table: "", column: newColumn() };

export const EMPTY: FormValue = { title: "", scope: "core", mode: "guided", input: { operations: [newOp("add_column")] } };

/** Formulário de requisição: o mesmo para criar e para corrigir (no corrigir, o modo não muda). */
export function RequestForm({ initial, editing = false, submitLabel, onSubmit }: {
  initial: FormValue;
  editing?: boolean;
  submitLabel: string;
  onSubmit: (v: RequestCreate) => Promise<void>;
}) {
  const [v, setV] = useState<FormValue>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // O formulário antigo só edita create_table e add_column; o construtor novo (Front do modo guiado) substitui este.
  const guided = v.mode === "guided" ? (v.input as { operations: Op[] }) : null;
  const sql = v.mode === "sql" ? (v.input as SqlInput) : null;
  const setOps = (operations: Op[]) => setV({ ...v, input: { operations } });
  const setOp = (i: number, op: Op) => guided && setOps(guided.operations.map((o, j) => (j === i ? op : o)));

  const switchMode = (mode: "guided" | "sql") =>
    setV({ ...v, mode, input: mode === "guided" ? { operations: [newOp("add_column")] } : { sql: "", rollback_sql: "" } });

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await onSubmit({ title: v.title, scope: v.scope, mode: v.mode, input: clean(v) });
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="stack" onSubmit={submit}>
      <div className="row">
        <label style={{ flex: 2, minWidth: 240 }}>
          Título
          <input id="title" value={v.title} onChange={(e) => setV({ ...v, title: e.target.value })} required />
        </label>
        <label style={{ flex: 1, minWidth: 160 }}>
          Escopo
          <input id="scope" value={v.scope} onChange={(e) => setV({ ...v, scope: e.target.value })}
            placeholder="core ou client:nome" required />
        </label>
      </div>

      {!editing && (
        <div className="row" role="radiogroup" aria-label="Modo">
          <label className="inline"><input type="radio" name="mode" checked={v.mode === "guided"} onChange={() => switchMode("guided")} /> Guiado</label>
          <label className="inline"><input type="radio" name="mode" checked={v.mode === "sql"} onChange={() => switchMode("sql")} /> SQL</label>
        </div>
      )}

      {guided && (
        <div className="stack">
          {guided.operations.map((op, i) => (
            <OpEditor key={i} op={op} index={i} onChange={(o) => setOp(i, o)}
              onRemove={guided.operations.length > 1 ? () => setOps(guided.operations.filter((_, j) => j !== i)) : undefined} />
          ))}
          <div className="row">
            <button type="button" onClick={() => setOps([...guided.operations, newOp("add_column")])}>+ Adicionar coluna</button>
            <button type="button" onClick={() => setOps([...guided.operations, newOp("create_table")])}>+ Criar tabela</button>
          </div>
        </div>
      )}

      {sql && (
        <div className="stack">
          <label>SQL<textarea id="sql" value={sql.sql} onChange={(e) => setV({ ...v, input: { ...sql, sql: e.target.value } })} required /></label>
          <label>Rollback (SQL que desfaz)<textarea id="rollback_sql" value={sql.rollback_sql}
            onChange={(e) => setV({ ...v, input: { ...sql, rollback_sql: e.target.value } })} required /></label>
        </div>
      )}

      {error && <div className="alert bad" role="alert">{error}</div>}
      <div className="row"><button className="primary" type="submit" disabled={busy}>{busy ? "Enviando…" : submitLabel}</button></div>
    </form>
  );
}

function OpEditor({ op, index, onChange, onRemove }: { op: Op; index: number; onChange: (o: Op) => void; onRemove?: () => void }) {
  const columns = op.type === "create_table" ? op.columns : [op.column];
  const setColumns = (cols: ColumnDef[]) =>
    onChange(op.type === "create_table" ? { ...op, columns: cols } : { ...op, column: cols[0] });
  return (
    <fieldset className="op">
      <div className="row spread">
        <strong>{index + 1}. {op.type === "create_table" ? "Criar tabela" : "Adicionar coluna"}</strong>
        {onRemove && <button type="button" onClick={onRemove}>Remover</button>}
      </div>
      <label>
        Tabela (schema.tabela)
        <input aria-label={`Tabela da operação ${index + 1}`} value={op.table} placeholder="iam.member"
          onChange={(e) => onChange({ ...op, table: e.target.value })} required />
      </label>
      {columns.map((c, i) => (
        <div className="cols" key={i}>
          <label>Coluna<input aria-label="Nome da coluna" value={c.name} onChange={(e) => setColumns(columns.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} required /></label>
          <label>Tipo<input aria-label="Tipo da coluna" value={c.data_type} placeholder="varchar(255)" onChange={(e) => setColumns(columns.map((x, j) => (j === i ? { ...x, data_type: e.target.value } : x)))} required /></label>
          <label className="inline"><input type="checkbox" checked={c.nullable} onChange={(e) => setColumns(columns.map((x, j) => (j === i ? { ...x, nullable: e.target.checked } : x)))} /> nulo</label>
          <label>Default<input aria-label="Default da coluna" value={c.default ?? ""} placeholder="'texto', 0, now()" onChange={(e) => setColumns(columns.map((x, j) => (j === i ? { ...x, default: e.target.value || null } : x)))} /></label>
          {op.type === "create_table" ? (
            <label className="inline"><input type="checkbox" checked={c.primary_key} onChange={(e) => setColumns(columns.map((x, j) => (j === i ? { ...x, primary_key: e.target.checked } : x)))} /> PK</label>
          ) : <span />}
          {op.type === "create_table" && columns.length > 1
            ? <button type="button" onClick={() => setColumns(columns.filter((_, j) => j !== i))}>×</button>
            : <span />}
        </div>
      ))}
      {op.type === "create_table" && (
        <div><button type="button" onClick={() => setColumns([...columns, newColumn()])}>+ Coluna</button></div>
      )}
    </fieldset>
  );
}

/** Tira `primary_key` do `add_column` (só vale no `create_table`). */
function clean(v: FormValue): GuidedInput | SqlInput {
  if (v.mode === "sql") return v.input as SqlInput;
  return {
    operations: (v.input as GuidedInput).operations.map((op) =>
      op.type === "add_column" ? { ...op, column: { ...op.column, primary_key: false } } : op),
  };
}
