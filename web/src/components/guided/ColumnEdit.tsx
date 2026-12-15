import { useEffect, useState } from "react";
import type { GuidedOp } from "../../types";
import { DefaultInput } from "./ColumnType";
import type { Col } from "./schema";

/** Default lido do banco sem o cast que o Postgres acrescenta: `'abc'::text` -> `'abc'`. */
export const stripCast = (d: string | null) => (d ? d.replace(/^('(?:[^']|'')*')::[a-z0-9_ ."()]+$/i, "$1") : null);

/** As operações que levam a coluna do estado atual ao editado (renomear por último: as outras usam o nome atual). */
export function columnChanges(table: string, c: Col, edit: { name: string; nullable: boolean; def: string | null }):
  { ops: GuidedOp[]; problems: string[] } {
  const ops: GuidedOp[] = [];
  const problems: string[] = [];
  const before = stripCast(c.default);
  if (edit.nullable !== c.nullable) {
    ops.push({ type: edit.nullable ? "drop_not_null" : "set_not_null", table, column: c.name });
  }
  if ((edit.def ?? null) !== (before ?? null)) {
    if (edit.def) ops.push({ type: "set_default", table, column: c.name, default: edit.def });
    else problems.push("Tirar o default ainda não tem operação guiada; use o modo SQL.");
  }
  const name = edit.name.trim();
  if (name && name !== c.name) ops.push({ type: "rename_column", table, column: c.name, new_name: name });
  if (!name) problems.push("A coluna precisa de nome.");
  return { ops, problems };
}

const LABEL: Record<string, string> = {
  set_not_null: "tornar obrigatória", drop_not_null: "tornar opcional", set_default: "definir default", rename_column: "renomear",
};

/**
 * Editar uma coluna que já existe na mesma grade de "+ Coluna": nome, obrigatória e default. O hub transforma o
 * que mudou nas operações guiadas (renomear, obrigatória/opcional, default). O tipo só muda no modo SQL.
 */
export function ColumnEdit({ table, col, onApply, onCancel, onDirty }: {
  table: string; col: Col; onApply: (ops: GuidedOp[]) => void; onCancel: () => void;
  onDirty?: (dirty: boolean) => void;  // há mudança ainda não aplicada
}) {
  const [name, setName] = useState(col.name);
  const [nullable, setNullable] = useState(col.nullable);
  const [def, setDef] = useState<string | null>(stripCast(col.default));
  const { ops, problems } = columnChanges(table, col, { name, nullable, def });
  const locked = col.primary_key || col.identity;
  const dirty = ops.length > 0;
  useEffect(() => { onDirty?.(dirty); return () => onDirty?.(false); }, [dirty]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div className="draft panel" aria-label={`Editar coluna ${col.name}`}>
      <table className="col-grid">
        <thead><tr><th>Coluna</th><th>Tipo</th><th className="center">Obrigatória</th><th>Default</th></tr></thead>
        <tbody><tr>
          <td><input aria-label="Nome da coluna" value={name} onChange={(e) => setName(e.target.value)} /></td>
          <td><span className="mono" title="Mudar o tipo só pelo modo SQL">{col.type ?? "?"}</span> <span className="muted small">· tipo só no SQL</span></td>
          <td className="center"><input type="checkbox" aria-label="Obrigatória (NOT NULL)" checked={!nullable} disabled={locked}
            title={locked ? (col.primary_key ? "chave primária é sempre obrigatória" : "identity é sempre obrigatória") : undefined}
            onChange={(e) => setNullable(!e.target.checked)} /></td>
          <td>{col.identity ? <span className="muted small">identity (gerado)</span>
            : <DefaultInput bare type={col.type} value={def} onChange={setDef} />}</td>
        </tr></tbody>
      </table>
      {problems.map((p) => <div key={p} className="alert warn small">{p}</div>)}
      <div className="row">
        <button type="button" className="primary" disabled={!ops.length || problems.length > 0} onClick={() => onApply(ops)}>
          Aplicar à requisição
        </button>
        <button type="button" onClick={onCancel}>Cancelar</button>
        <span className="muted small">
          {ops.length ? `Vai gerar: ${ops.map((o) => LABEL[o.type]).join(", ")}.` : "Mude o nome, a obrigatoriedade ou o default."}
        </span>
      </div>
    </div>
  );
}
