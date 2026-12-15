import type { HouseRuleKind, HouseRuleTarget } from "./types";

/** Objetos e conferências das regras da casa do linter (Gestão > Linter). */
export const TARGET_LABEL: Record<HouseRuleTarget, string> = {
  table: "Tabela", column: "Coluna", index: "Índice", primary_key: "Chave primária", foreign_key: "Chave estrangeira",
  unique: "Restrição única", check: "Check", view: "View", function: "Function", trigger_function: "Function de trigger",
  procedure: "Procedure", trigger: "Trigger", schema: "Schema", sequence: "Sequence", type: "Tipo", any: "Qualquer comando",
};
export const KIND_LABEL: Record<HouseRuleKind, string> = {
  name: "Nome segue o padrão", require: "Precisa ter o trecho", forbid: "Não pode ter o trecho",
};

const BODY_TARGETS: HouseRuleTarget[] = ["table", "view", "function", "trigger_function", "procedure", "trigger"];
/** O que dá para conferir em cada objeto. Espelha o `problem` de app/runner/house.py. */
export const kindsOf = (t: HouseRuleTarget): HouseRuleKind[] =>
  t === "any" ? ["forbid"] : BODY_TARGETS.includes(t) ? ["name", "require", "forbid"] : ["name"];
