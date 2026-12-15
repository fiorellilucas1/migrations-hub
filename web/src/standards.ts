import { opDef } from "./components/guided/catalog";
import type { GuidedOp, HouseRuleTarget, StandardsReview } from "./types";

/**
 * Padrões do time na requisição: o nome que o hub sugere e o resumo do que está fora.
 *
 * O nome sai do padrão das regras ligadas, quando ele é simples: letras, `{tabela}`, alternativas `(ix|uq)` e um
 * trecho livre (`[a-z0-9_]+`, `.+`). Com qualquer outra coisa o hub não inventa: fica a sugestão dele, e quem diz se
 * o nome vale é a conferência do servidor. Como só padrões simples são executados aqui, nenhum trava a tela.
 */
export type Standard = StandardsReview["rules"][number];
const TARGET: Partial<Record<GuidedOp["type"], HouseRuleTarget>> = {
  create_index: "index", add_unique: "unique", add_primary_key: "primary_key", add_foreign_key: "foreign_key",
};
const FREE = "\0", TABLE = "{tabela}", MAX = 64;
const PIECE = /^(?:\{tabela\}|[A-Za-z0-9_]|(?:\[(?:[A-Za-z0-9_-])+\]|\\w|\.)(?:[+*]|\{\d+(?:,\d*)?\})?)/;

/** Os formatos que o padrão aceita, com \0 no trecho livre; null se ele não é simples. */
export function templates(pattern: string): string[] | null {
  // Vários trechos de tamanho livre no mesmo padrão testam combinações demais: deixa para o servidor.
  if ((pattern.match(/[+*]|\{\d/g) ?? []).length > 4) return null;
  let i = 0;
  const alternatives = (): string[] | null => {
    const out: string[] = [];
    let current = [""];
    for (;;) {
      if (pattern[i] === "(") {
        i += pattern.startsWith("(?:", i) ? 3 : 1;
        const inner = alternatives();
        if (!inner || pattern[i] !== ")") return null;
        i++;
        if (/[+*?{]/.test(pattern[i] ?? "") && !pattern.startsWith(TABLE, i)) return null;
        current = current.flatMap((a) => inner.map((b) => a + b));
      } else if (pattern[i] === "|") {
        out.push(...current); current = [""]; i++;
      } else if (i >= pattern.length || pattern[i] === ")") {
        out.push(...current);
        return out.length > MAX ? null : [...new Set(out.map((t) => t.replace(/\0+/g, FREE)))];
      } else {
        const m = PIECE.exec(pattern.slice(i));
        if (!m) return null;
        const next = pattern[i + m[0].length] ?? "";
        if (/[+*?]/.test(next) || (next === "{" && !pattern.startsWith(TABLE, i + m[0].length))) return null;
        current = current.map((a) => a + (m[0] === TABLE || /^[A-Za-z0-9_]$/.test(m[0]) ? m[0] : FREE));
        i += m[0].length;
      }
      if (current.length > MAX) return null;
    }
  };
  const all = alternatives();
  return all && i >= pattern.length ? all : null;
}

const tableOf = (op: GuidedOp) => ("table" in op ? op.table.split(".").pop() ?? "" : "");
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const rulesOf = (op: GuidedOp, rules: Standard[]) => rules.filter((r) => r.kind === "name" && r.target === TARGET[op.type]);

/** O nome segue as regras? null quando alguma não é simples (quem sabe é o servidor). */
export function followsStandards(op: GuidedOp, name: string, rules: Standard[]): boolean | null {
  let sure: boolean | null = true;
  for (const r of rulesOf(op, rules)) {
    if (!templates(r.pattern)) { sure = null; continue; }
    if (!new RegExp(`^(?:${r.pattern.split(TABLE).join(escape(tableOf(op)))})$`).test(name)) return false;
  }
  return sure;
}

/** O nome que o hub dá à operação: a sugestão dele, ou a primeira que segue as regras ligadas. */
export function suggestName(op: GuidedOp, rules: Standard[]): string {
  const fallback = opDef(op.type)?.suggestName?.(op) ?? "";
  if (!fallback || followsStandards(op, fallback, rules) !== false) return fallback;
  const o = op as { columns?: string[]; references_table?: string; unique?: boolean };
  const columns = (o.columns ?? []).map((c) => c.trim()).filter(Boolean);
  const referenced = (o.references_table ?? "").split(".").pop() ?? "";
  const rests = op.type === "add_foreign_key" ? [referenced, columns.join("_")] : [columns.join("_")];
  const shapes = rulesOf(op, rules).flatMap((r) => templates(r.pattern) ?? []);
  // Índice único: prefere o prefixo de único (uq_, ux_) quando a regra aceita os dois.
  if (op.type === "create_index") shapes.sort((a, b) => (Number(b.startsWith("u")) - Number(a.startsWith("u"))) * (o.unique ? 1 : -1));
  for (const shape of shapes) {
    for (const rest of rests) {
      const name = shape.split(TABLE).join(tableOf(op)).split(FREE).join(rest).slice(0, 63);
      if (name && followsStandards(op, name, rules) === true) return name;
    }
  }
  return fallback;
}

export type State = "error" | "warning" | "ok" | "none";
export const how = (r: Standard) =>
  r.message || r.hint || (r.pattern ? `${r.kind === "name" ? "Padrão" : r.kind === "require" ? "Precisa ter" : "Não pode ter"}: ${r.pattern}` : "");
export function stateOf(r: Standard, review: StandardsReview): State {
  return review.findings.some((f) => f.rule === r.key) ? r.level : r.checked ? "ok" : "none";
}
const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** A frase antes do botão de enviar; null quando não há nada conferido. */
export function summaryOf(review: StandardsReview): { tone: "bad" | "warn" | "ok"; text: string } | null {
  const errors = review.findings.filter((f) => f.level === "error").length, warnings = review.findings.length - errors;
  const w = count(warnings, "aviso", "avisos");
  if (errors) return { tone: "bad", text: `O check vai reprovar: ${count(errors, "erro", "erros")}${warnings ? ` e ${w}` : ""} nos padrões do time.` };
  if (warnings) return { tone: "warn", text: `${w} nos padrões do time. Dá para enviar; o DBA vai ver.` };
  return review.rules.some((r) => r.checked) ? { tone: "ok", text: "Dentro dos padrões do time." } : null;
}
