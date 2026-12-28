import type { HouseRuleKind, HouseRuleTarget } from "./types";

/** Objetos e conferências das regras da casa do linter (Gestão > Linter). Espelha KINDS e ITEMS de app/checker/house.py. */
export const TARGET_LABEL: Record<HouseRuleTarget, string> = {
  table: "Tabela", column: "Coluna", constraint: "Constraint", index: "Índice", primary_key: "Chave primária", foreign_key: "Chave estrangeira",
  unique: "Restrição única", check: "Check", view: "View", function: "Function", trigger_function: "Function de trigger",
  procedure: "Procedure", trigger: "Trigger", schema: "Schema", sequence: "Sequence", type: "Tipo", any: "Qualquer comando",
};

/** Os objetos na ordem do menu da tela. Constraint junta os quatro tipos: cada um tem o seu formato de nome. */
export const OBJECTS: { name: string; targets: HouseRuleTarget[] }[] = [
  { name: "Tabela", targets: ["table"] }, { name: "Coluna", targets: ["column"] },
  { name: "Constraint", targets: ["constraint", "primary_key", "foreign_key", "unique", "check"] },
  { name: "Índice", targets: ["index"] }, { name: "View", targets: ["view"] }, { name: "Function", targets: ["function"] },
  { name: "Function de trigger", targets: ["trigger_function"] }, { name: "Procedure", targets: ["procedure"] },
  { name: "Trigger", targets: ["trigger"] }, { name: "Sequence", targets: ["sequence"] }, { name: "Schema", targets: ["schema"] },
  { name: "Tipo", targets: ["type"] }, { name: "Qualquer comando", targets: ["any"] },
];

// --- montadas na tela -------------------------------------------------------------------------------------------

export type Params = { columns?: string[]; types?: string[]; items?: string[]; prefixes?: string[]; with_table?: boolean; suffix?: string; type?: string };
export type Check = { target: HouseRuleTarget; kind: HouseRuleKind; title: string; start: Params; suggest?: string[]; note?: string };
const ROUTINE_BLOCKS = ["search_path", "exception", "header_comment"], ROUTINE_BANS = ["security_definer", "dynamic_sql", "commit"];
export const ITEM_LABEL: Record<string, string> = {
  search_path: "search_path fixo", exception: "bloco EXCEPTION", header_comment: "comentário no topo", security_definer: "SECURITY DEFINER",
  dynamic_sql: "EXECUTE de texto montado", commit: "COMMIT", grant_public: "GRANT para PUBLIC", update_without_where: "UPDATE sem WHERE",
  delete_without_where: "DELETE sem WHERE", truncate: "TRUNCATE", disable_trigger: "DISABLE TRIGGER",
};
const format = (target: HouseRuleTarget, prefix: string, withTable = false, title = "O nome segue o formato", note?: string): Check =>
  ({ target, kind: "format", title, start: { prefixes: prefix ? [prefix] : [], with_table: withTable }, note });
const routine = (target: HouseRuleTarget, prefix: string): Check[] => [
  { target, kind: "blocks", title: "Precisa ter os blocos", start: { items: ["search_path"] }, suggest: ROUTINE_BLOCKS },
  { target, kind: "no_blocks", title: "Não pode ter", start: { items: ["security_definer"] }, suggest: ROUTINE_BANS },
  format(target, prefix),
];
const GUIDED_PK = "O nome que o Liquibase dá no modo guiado (pedido_pkey) também passa.";
export const CHECKS: Check[] = [
  { target: "table", kind: "columns", title: "Precisa ter as colunas", start: { columns: ["created_at"] },
    suggest: ["created_at", "created_by", "updated_at", "updated_by", "deleted_at"] },
  { target: "table", kind: "has_pk", title: "Precisa ter chave primária", start: {} },
  { target: "table", kind: "has_comment", title: "Precisa ter comentário", start: {},
    note: "O modo guiado não escreve comentário: em Erro, ele não cria mais tabela." },
  format("table", ""),
  { target: "column", kind: "type_by_name", title: "O tipo combina com o nome", start: { suffix: "_at", type: "timestamptz" } },
  { target: "column", kind: "no_types", title: "Não pode usar os tipos", start: { types: ["money"] }, suggest: ["money", "char", "timestamp", "json", "serial"] },
  format("column", ""),
  { target: "constraint", kind: "named", title: "Precisa ter o nome escrito", start: {} },
  format("primary_key", "pk", true, "Nome da chave primária", GUIDED_PK), format("foreign_key", "fk", true, "Nome da chave estrangeira"),
  format("unique", "uq", true, "Nome da restrição única"), format("check", "ck", true, "Nome do check"),
  format("index", "ix", true),
  { target: "view", kind: "no_star", title: "Não pode usar SELECT *", start: {} }, format("view", "vw"),
  ...routine("function", "fn"), ...routine("trigger_function", "fn"), ...routine("procedure", "sp"),
  format("trigger", "trg", true), format("sequence", "sq"), format("schema", ""), format("type", "tp"),
  { target: "any", kind: "no_blocks", title: "Não pode aparecer", start: { items: ["grant_public"] },
    suggest: ["grant_public", "update_without_where", "delete_without_where", "truncate", "disable_trigger"] },
];
export const WITH_TABLE: HouseRuleTarget[] = ["index", "primary_key", "foreign_key", "unique", "check", "trigger"];

// --- de expressão regular ---------------------------------------------------------------------------------------

export type PatternKind = "name" | "require" | "forbid";
export const KIND_LABEL: Record<PatternKind, string> = {
  name: "Nome segue o padrão", require: "Precisa ter o trecho", forbid: "Não pode ter o trecho",
};
export const isPattern = (k: HouseRuleKind): k is PatternKind => k === "name" || k === "require" || k === "forbid";
const BODY_TARGETS: HouseRuleTarget[] = ["table", "view", "function", "trigger_function", "procedure", "trigger"];
/** O que dá para conferir com expressão em cada objeto. Espelha o `problem` de app/checker/house.py. */
export const kindsOf = (t: HouseRuleTarget): PatternKind[] =>
  t === "any" ? ["forbid"] : BODY_TARGETS.includes(t) ? ["name", "require", "forbid"] : ["name"];
