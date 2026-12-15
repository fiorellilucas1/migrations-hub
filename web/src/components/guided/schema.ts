import type { GuidedOp, ScopeSchema } from "../../types";

/**
 * O schema do escopo (baseline + main) com as operações da própria requisição aplicadas por cima: o que a
 * requisição cria aparece como "new", o que ela muda como "changed". Assim a operação 3 já enxerga a coluna
 * criada na 1. Também diz quais operações fazem sentido em cada tabela e coluna (e por que não).
 */
export type Mark = "base" | "new" | "changed";
export type Col = { name: string; type: string | null; nullable: boolean; default: string | null;
  primary_key: boolean; identity: boolean; mark: Mark };
export type Idx = { name: string; columns: string[]; unique: boolean; primary: boolean; mark: Mark };
export type Fk = { name: string; columns: string[]; references_table: string; references_columns: string[]; mark: Mark };
export type Table = { schema: string; name: string; mark: Mark; columns: Col[]; indexes: Idx[]; foreign_keys: Fk[] };
export type Seq = { schema: string; name: string; mark: Mark };
export type Eff = { schemas: string[]; tables: Table[]; sequences: Seq[] };

export const key = (t: { schema: string; name: string }) => `${t.schema}.${t.name}`;
const split = (qualified: string): [string, string] => {
  const s = (qualified ?? "").trim();
  const i = s.indexOf(".");
  return i < 0 ? ["public", s] : [s.slice(0, i), s.slice(i + 1)];
};
const touch = <T extends { mark: Mark }>(x: T) => { if (x.mark === "base") x.mark = "changed"; };
const list = (xs: unknown) => (Array.isArray(xs) ? xs.map((c) => String(c).trim()).filter(Boolean) : []);

export function effective(schema: ScopeSchema, ops: GuidedOp[]): Eff {
  const tables: Table[] = [];
  const sequences: Seq[] = [];
  const schemas = new Set<string>();
  for (const s of schema.schemas) {
    schemas.add(s.name);
    for (const t of s.tables) {
      tables.push({
        schema: s.name, name: t.name, mark: "base",
        columns: t.columns.map((c) => ({ ...c, mark: "base" as Mark })),
        indexes: t.indexes.map((i) => ({ ...i, mark: "base" as Mark })),
        foreign_keys: t.foreign_keys.map((f) => ({ ...f, mark: "base" as Mark })),
      });
    }
    for (const q of s.sequences) sequences.push({ schema: s.name, name: q, mark: "base" });
  }
  const find = (qualified: string) => {
    const [s, n] = split(qualified);
    return tables.find((t) => t.schema === s && t.name === n);
  };
  const col = (t: Table | undefined, name: string) => t?.columns.find((c) => c.name === name);

  for (const op of ops as any[]) {
    const t = op.table !== undefined ? find(op.table) : undefined;
    switch (op.type) {
      case "create_table": {
        const [s, n] = split(op.table);
        if (!n || find(op.table)) break;
        schemas.add(s);
        tables.push({ schema: s, name: n, mark: "new", indexes: [], foreign_keys: [],
          columns: (op.columns ?? []).filter((c: any) => c.name).map((c: any) => ({
            name: c.name, type: c.data_type || null, nullable: !!c.nullable && !c.primary_key, default: c.default ?? null,
            primary_key: !!c.primary_key, identity: false, mark: "new" })) });
        break;
      }
      case "rename_table":
        if (t && op.new_name) {
          const old = key(t);
          t.name = String(op.new_name).trim(); touch(t);
          for (const f of tables.flatMap((x) => x.foreign_keys)) if (f.references_table === old) f.references_table = key(t);
        }
        break;
      case "add_column":
        if (t && op.column?.name && !col(t, op.column.name)) {
          t.columns.push({ name: op.column.name, type: op.column.data_type || null, nullable: !!op.column.nullable,
            default: op.column.default ?? null, primary_key: false, identity: false, mark: "new" });
          touch(t);
        }
        break;
      case "rename_column": {
        const c = col(t, op.column);
        if (!t || !c || !op.new_name) break;
        const old = c.name, name = String(op.new_name).trim();
        const swap = (cs: string[]) => cs.map((x) => (x === old ? name : x));
        c.name = name; touch(c);
        // índices e chaves estrangeiras seguem a coluna, como no banco
        for (const i of t.indexes) i.columns = swap(i.columns);
        for (const f of t.foreign_keys) f.columns = swap(f.columns);
        for (const f of tables.flatMap((x) => x.foreign_keys)) if (f.references_table === key(t)) f.references_columns = swap(f.references_columns);
        break;
      }
      case "set_not_null": { const c = col(t, op.column); if (c) { c.nullable = false; touch(c); } break; }
      case "drop_not_null": { const c = col(t, op.column); if (c) { c.nullable = true; touch(c); } break; }
      case "set_default": { const c = col(t, op.column); if (c) { c.default = op.default || null; touch(c); } break; }
      case "create_index": case "add_unique": case "add_primary_key": {
        if (!t) break;
        const columns = list(op.columns);
        const primary = op.type === "add_primary_key";
        t.indexes.push({ name: op.name || "(nome sugerido)", columns, unique: primary || op.type === "add_unique" || !!op.unique,
          primary, mark: "new" });
        if (primary) for (const c of t.columns) if (columns.includes(c.name)) { c.primary_key = true; c.nullable = false; touch(c); }
        break;
      }
      case "add_foreign_key":
        if (t) t.foreign_keys.push({ name: op.name || "(nome sugerido)", columns: list(op.columns),
          references_table: op.references_table, references_columns: list(op.references_columns), mark: "new" });
        break;
      case "create_sequence": {
        const [s, n] = split(op.sequence);
        if (n && !sequences.some((q) => q.schema === s && q.name === n)) { schemas.add(s); sequences.push({ schema: s, name: n, mark: "new" }); }
        break;
      }
      case "rename_sequence": {
        const [s, n] = split(op.sequence);
        const q = sequences.find((x) => x.schema === s && x.name === n);
        if (q && op.new_name) { q.name = String(op.new_name).trim(); touch(q); }
        break;
      }
    }
  }
  tables.sort((a, b) => key(a).localeCompare(key(b)));
  return { schemas: [...schemas].sort(), tables, sequences };
}

/** Operações da tabela inteira. */
export function tableOps(t: Table): { type: "add_column" | "create_index" | "add_unique" | "add_foreign_key" | "add_primary_key" | "rename_table"; label: string; off?: string }[] {
  return [
    { type: "add_column", label: "+ Coluna" },
    { type: "create_index", label: "+ Índice" },
    { type: "add_unique", label: "+ Único" },
    { type: "add_foreign_key", label: "+ Chave estrangeira" },
    { type: "add_primary_key", label: "+ Chave primária",
      off: t.indexes.some((i) => i.primary) || t.columns.some((c) => c.primary_key) ? "já tem" : undefined },
    { type: "rename_table", label: "Renomear tabela" },
  ];
}
