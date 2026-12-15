import type { ColumnDef, GuidedOp } from "../../types";

/**
 * Catálogo das operações do modo guiado: rótulo, categoria, campos do editor, frase de resumo e nome sugerido.
 * Todas viram changes do Liquibase com rollback automático (ver docs/api.md).
 */
export type OpType = GuidedOp["type"];
export type FieldKind = "table" | "ident" | "columns" | "default" | "bool" | "int" | "sequence";
export type Field = { key: string; label: string; kind: FieldKind; placeholder?: string };
export type OpDef = {
  type: OpType;
  label: string;
  category: string;
  fields: Field[];          // create_table e add_column têm editor próprio (colunas)
  summary: (op: any) => string;
  suggestName?: (op: any) => string;
};

export const newColumn = (): ColumnDef => ({ name: "", data_type: "", nullable: true, default: null, primary_key: false });

const T: Field = { key: "table", label: "Tabela", kind: "table", placeholder: "iam.member" };
const COLS: Field = { key: "columns", label: "Colunas", kind: "columns", placeholder: "member_id, created_at" };
const COL: Field = { key: "column", label: "Coluna", kind: "ident", placeholder: "name" };
const NAME = (placeholder: string): Field => ({ key: "name", label: "Nome", kind: "ident", placeholder });

const v = (x: unknown) => (typeof x === "string" && x.trim() ? x.trim() : "…");
const cols = (xs: unknown) => {
  const list = Array.isArray(xs) ? xs.map((c) => String(c).trim()).filter(Boolean) : [];
  return list.length ? list.join(", ") : "…";
};
const shortTable = (t: unknown) => (typeof t === "string" ? t.split(".").pop() ?? "" : "");
const cut = (s: string) => s.slice(0, 63);
const colPart = (xs: unknown) => (Array.isArray(xs) ? xs.map((c) => String(c).trim()).filter(Boolean).join("_") : "");

export const CATEGORIES = ["Tabelas", "Colunas", "Índices e restrições", "Sequências"] as const;

export const OPS: OpDef[] = [
  { type: "create_table", label: "Criar tabela", category: "Tabelas", fields: [],
    summary: (op) => `Criar a tabela ${v(op.table)} · ${op.columns?.length ?? 0} coluna(s)` },
  { type: "rename_table", label: "Renomear tabela", category: "Tabelas",
    fields: [T, { key: "new_name", label: "Novo nome", kind: "ident", placeholder: "membro" }],
    summary: (op) => `Renomear a tabela ${v(op.table)} para ${v(op.new_name)}` },

  { type: "add_column", label: "Adicionar coluna", category: "Colunas", fields: [],
    summary: (op) => `Adicionar a coluna ${v(op.column?.name)} ${op.column?.data_type || ""} em ${v(op.table)}` },
  { type: "rename_column", label: "Renomear coluna", category: "Colunas",
    fields: [T, COL, { key: "new_name", label: "Novo nome", kind: "ident", placeholder: "nome" }],
    summary: (op) => `Renomear a coluna ${v(op.column)} para ${v(op.new_name)} em ${v(op.table)}` },
  { type: "set_not_null", label: "Tornar obrigatória", category: "Colunas", fields: [T, COL],
    summary: (op) => `Tornar ${v(op.column)} obrigatória (NOT NULL) em ${v(op.table)}` },
  { type: "drop_not_null", label: "Tornar opcional", category: "Colunas", fields: [T, COL],
    summary: (op) => `Tornar ${v(op.column)} opcional (aceita nulo) em ${v(op.table)}` },
  { type: "set_default", label: "Definir default", category: "Colunas",
    fields: [T, COL, { key: "default", label: "Default", kind: "default", placeholder: "'texto', 0, now()" }],
    summary: (op) => `Default de ${v(op.column)} em ${v(op.table)}: ${v(op.default)}` },

  { type: "create_index", label: "Criar índice", category: "Índices e restrições",
    fields: [T, COLS, NAME("ix_tabela_coluna"), { key: "unique", label: "Único (unique)", kind: "bool" }],
    summary: (op) => `Criar índice${op.unique ? " único" : ""} em ${v(op.table)} (${cols(op.columns)})`,
    suggestName: (op) => cut(`${op.unique ? "ux" : "ix"}_${shortTable(op.table)}_${colPart(op.columns)}`) },
  { type: "add_foreign_key", label: "Chave estrangeira", category: "Índices e restrições",
    fields: [T, COLS, { key: "references_table", label: "Referencia a tabela", kind: "table", placeholder: "iam.member" },
      { key: "references_columns", label: "Colunas referenciadas", kind: "columns", placeholder: "id" }, NAME("fk_tabela_referencia")],
    summary: (op) => `Chave estrangeira ${v(op.table)} (${cols(op.columns)}) → ${v(op.references_table)} (${cols(op.references_columns)})`,
    suggestName: (op) => cut(`fk_${shortTable(op.table)}_${shortTable(op.references_table)}`) },
  { type: "add_unique", label: "Único (unique)", category: "Índices e restrições", fields: [T, COLS, NAME("uq_tabela_coluna")],
    summary: (op) => `Único em ${v(op.table)} (${cols(op.columns)})`,
    suggestName: (op) => cut(`uq_${shortTable(op.table)}_${colPart(op.columns)}`) },
  { type: "add_primary_key", label: "Chave primária", category: "Índices e restrições", fields: [T, COLS, NAME("pk_tabela")],
    summary: (op) => `Chave primária em ${v(op.table)} (${cols(op.columns)})`,
    suggestName: (op) => cut(`pk_${shortTable(op.table)}`) },

  { type: "create_sequence", label: "Criar sequência", category: "Sequências",
    fields: [{ key: "sequence", label: "Sequência", kind: "sequence", placeholder: "iam.member_code_seq" },
      { key: "start", label: "Começa em", kind: "int" }, { key: "increment", label: "Incremento", kind: "int" }],
    summary: (op) => `Criar a sequência ${v(op.sequence)}` },
  { type: "rename_sequence", label: "Renomear sequência", category: "Sequências",
    fields: [{ key: "sequence", label: "Sequência", kind: "sequence", placeholder: "iam.member_code_seq" },
      { key: "new_name", label: "Novo nome", kind: "ident", placeholder: "member_codigo_seq" }],
    summary: (op) => `Renomear a sequência ${v(op.sequence)} para ${v(op.new_name)}` },
];

export const opDef = (type: string) => OPS.find((o) => o.type === type);

/** Operação nova, vazia, do tipo pedido. */
export function newOp(type: OpType): GuidedOp {
  switch (type) {
    case "create_table":
      return { type, table: "", columns: [{ ...newColumn(), name: "id", data_type: "bigint", nullable: false, primary_key: true }] };
    case "add_column": return { type, table: "", column: newColumn() };
    case "create_index": return { type, table: "", columns: [], name: "", unique: false };
    case "add_foreign_key": return { type, table: "", columns: [], references_table: "", references_columns: [], name: "" };
    case "add_unique": case "add_primary_key": return { type, table: "", columns: [], name: "" };
    case "set_not_null": case "drop_not_null": return { type, table: "", column: "" };
    case "set_default": return { type, table: "", column: "", default: "" };
    case "rename_column": return { type, table: "", column: "", new_name: "" };
    case "rename_table": return { type, table: "", new_name: "" };
    case "create_sequence": return { type, sequence: "", start: null, increment: null };
    case "rename_sequence": return { type, sequence: "", new_name: "" };
  }
}

/** O que vai para a API: listas sem itens vazios, nome sugerido (`nameFor`, pelos padrões do time) quando ficou em branco, sem PK no add_column. */
export function cleanOp(op: GuidedOp, nameFor?: (op: GuidedOp) => string): GuidedOp {
  const o: any = { ...op };
  for (const k of ["columns", "references_columns"]) {
    if (Array.isArray(o[k]) && typeof o[k][0] !== "object") o[k] = o[k].map((c: string) => c.trim()).filter(Boolean);
  }
  const def = opDef(o.type);
  if (def?.suggestName && !String(o.name ?? "").trim()) o.name = nameFor?.(o) || def.suggestName(o);
  if (o.type === "add_column") o.column = { ...o.column, primary_key: false };
  return o;
}
