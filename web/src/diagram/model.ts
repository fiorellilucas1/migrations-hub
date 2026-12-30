import type { ScopeSchema } from "../types";

/**
 * O schema de um escopo no formato do diagrama: tabelas, ligações (só as FKs que existem no banco: nada
 * é deduzido pelo nome) e consultas prontas ("quem esta tabela referencia", "quem aponta para ela"). Função pura, sem tela.
 */
export type DiagramColumn = { name: string; type: string; nullable: boolean; pk: boolean; fk: boolean; unique: boolean };
export type DiagramTable = { id: string; schema: string; name: string; columns: DiagramColumn[]; partitions: number;
  /** Existe neste cliente e não no whitelabel. */
  own: boolean };
export type Relation = {
  from: string; to: string; fromColumns: string[]; toColumns: string[];
  /** A coluna que representa a ligação no desenho: uma FK composta vira uma seta só. */
  column: string; ref: string;
  oneToOne: boolean;
};
/** `order`: os schemas na ordem em que apareceram no escopo; a cor sai daí. */
export type SchemaData = { tables: DiagramTable[]; relations: Relation[]; audit: Relation[]; order: string[] };
export type Model = {
  tables: Map<string, DiagramTable>; relations: Relation[]; audit: Relation[]; bySchema: Map<string, string[]>;
  out: (id: string) => Relation[]; into: (id: string) => Relation[]; degree: (id: string) => number;
};

export const schemaOf = (id: string) => id.slice(0, id.indexOf("."));
export const nameOf = (id: string) => id.slice(id.indexOf(".") + 1);
export const plural = (n: number, one: string, many: string) => `${n.toLocaleString("pt-BR")} ${n === 1 ? one : many}`;
export const shortType = (t: string) => t.replace("character varying", "varchar").replace("timestamp without time zone", "timestamp")
  .replace("timestamp with time zone", "timestamptz").replace("time without time zone", "time")
  .replace("double precision", "double").replace(/^character\b/, "char");

/** created_by e companhia ligam quase toda tabela à de usuários: ficam fora do desenho, só contadas. */
const AUDIT = new Set(["created_by", "updated_by", "deleted_by"]);
/** O checker lista cada partição como tabela. Elas têm as colunas da tabela mãe e o nome dela com a data: `pagamento_2026_01`. */
const PARTITION = /^(.+?)_(?:p?\d{4}(?:_?\d{2}){0,2}|p\d+|default)$/;

const push = <K, V>(map: Map<K, V[]>, key: K, value: V) => { const list = map.get(key); if (list) list.push(value); else map.set(key, [value]); };
const same = (a: string[], b: string[]) => a.length === b.length && a.every((x) => b.includes(x));

/** `shared`: o schema do whitelabel, para marcar as tabelas que só este cliente tem. */
export function readSchema(schema: ScopeSchema, shared?: ScopeSchema | null): SchemaData {
  const raw = schema.schemas.flatMap((s) => s.tables.map((t) => ({ ...t, id: `${s.name}.${t.name}`, schema: s.name })));
  const rawById = new Map(raw.map((t) => [t.id, t]));
  const partitions = new Map<string, number>();
  const parents = raw.filter((t) => {
    const base = PARTITION.exec(t.name)?.[1], parent = base && rawById.get(`${t.schema}.${base}`);
    if (!parent || !same(t.columns.map((c) => c.name), parent.columns.map((c) => c.name))) return true;
    partitions.set(parent.id, (partitions.get(parent.id) ?? 0) + 1);
    return false;
  });
  // Whitelabel sem v0 (ou com a de exemplo) quase não tem as tabelas do cliente: aí a marca não diria nada.
  const common = new Set(shared?.schemas.flatMap((s) => s.tables.map((t) => `${s.name}.${t.name}`)));
  const known = parents.filter((t) => common.has(t.id)).length * 2 >= parents.length ? common : null;

  const tables: DiagramTable[] = parents.map((t) => {
    const fks = new Set(t.foreign_keys.flatMap((f) => f.columns));
    return {
      id: t.id, schema: t.schema, name: t.name, partitions: partitions.get(t.id) ?? 0, own: !!known && !known.has(t.id),
      columns: t.columns.map((c) => ({ name: c.name, type: c.type ?? "?", nullable: c.nullable, pk: c.primary_key, fk: fks.has(c.name),
        unique: t.indexes.some((i) => i.unique && !i.primary && same(i.columns, [c.name])) })),
    };
  });
  const byId = new Map(tables.map((t) => [t.id, t]));

  // Numa FK composta, a coluna que mais identifica a ligação é a menos repetida nas outras FKs da tabela.
  const uses = new Map<string, number>();
  for (const t of parents) for (const f of t.foreign_keys) for (const c of f.columns) uses.set(`${t.id}|${c}`, (uses.get(`${t.id}|${c}`) ?? 0) + 1);

  const relations: Relation[] = [], audit: Relation[] = [], seen = new Set<string>();
  for (const t of parents) {
    const table = byId.get(t.id)!;
    const uniques = [table.columns.filter((c) => c.pk).map((c) => c.name), ...t.indexes.filter((i) => i.unique).map((i) => i.columns)];
    for (const f of t.foreign_keys) {
      const target = f.references_table, key = `${t.id}|${f.columns}|${target}|${f.references_columns}`;
      if (!byId.has(target) || seen.has(key)) continue;
      seen.add(key);
      const weight = (c: string) => (uses.get(`${t.id}|${c}`) ?? 0) * 2 + (table.columns.some((x) => x.name === c && x.pk) ? 1 : 0);
      const main = f.columns.reduce((best, c, i) => (weight(c) < weight(f.columns[best]) ? i : best), 0);
      const relation: Relation = { from: t.id, to: target, fromColumns: f.columns, toColumns: f.references_columns,
        column: f.columns[main], ref: f.references_columns[main],
        oneToOne: uniques.some((u) => u.length > 0 && same(u, f.columns)) };
      if (f.columns.length === 1 && AUDIT.has(f.columns[0])) audit.push(relation); else relations.push(relation);
    }
  }
  return { tables, relations, audit, order: schema.schema_order ?? [] };
}

/** Os tipos de tabela que dá para esconder. Quem diz é o nome da tabela (ou do schema, no caso de teste). */
export type Kind = "temp" | "backup" | "migration" | "test" | "log" | "loose";
export const KINDS: { kind: Kind; label: string; help: string; name?: RegExp; schema?: RegExp }[] = [
  { kind: "temp", label: "Temporárias", help: "tmp, temp, staging", name: /(^|_)(te?mp|temporari[ao]s?|staging|stg)\d*(_|$)/i },
  { kind: "backup", label: "Backup e cópias", help: "bkp, backup, old, copia", name: /(^|_)(bkp|bkup|backup|bak|old|copy|copia|antig[ao])\d*(_|$)/i },
  { kind: "migration", label: "Migração", help: "migrations, migrate, changelog", name: /(^|_)(migrations?|migrate|migracao|databasechangelog(lock)?|flyway)(_|$)/i },
  { kind: "test", label: "Teste", help: "teste, e2e, loadtest, também no schema", name: /(^|_)(testes?|tests?|e2e|loadtest)(_|$)/i, schema: /(^|_)(testes?|tests?)(_|$)/i },
  { kind: "log", label: "Log e histórico", help: "log, historico, audit", name: /(^|_)(logs?|historicos?|history|hist|audit|auditoria)(_|$)/i },
  { kind: "loose", label: "Sem ligação", help: "nenhuma FK, fora as de auditoria" },
];

/** As tabelas de cada tipo. Uma tabela pode ser de mais de um. */
export function tablesByKind(data: SchemaData): Map<Kind, Set<string>> {
  const linked = new Set(data.relations.filter((r) => r.from !== r.to).flatMap((r) => [r.from, r.to]));
  return new Map(KINDS.map(({ kind, name, schema }) => [kind, new Set(data.tables
    .filter((t) => (name ? name.test(t.name) || !!schema?.test(t.schema) : !linked.has(t.id))).map((t) => t.id))]));
}

/** Os dados com os filtros da tela aplicados. `hidden`: as tabelas que saem de tudo, com as ligações delas. */
export function buildModel(data: SchemaData, { ownOnly = false, hidden = new Set<string>() as ReadonlySet<string> } = {}): Model {
  const tables = new Map(data.tables.filter((t) => !hidden.has(t.id)).map((t) => [t.id, t]));
  const relations = data.relations.filter((r) => tables.has(r.from) && tables.has(r.to));
  const out = new Map<string, Relation[]>(), into = new Map<string, Relation[]>(), bySchema = new Map<string, string[]>();
  for (const r of relations) { push(out, r.from, r); push(into, r.to, r); }
  for (const t of tables.values()) if (!ownOnly || t.own) push(bySchema, t.schema, t.id);
  const outOf = (id: string) => out.get(id) ?? [], intoOf = (id: string) => into.get(id) ?? [];
  return { tables, relations, audit: data.audit.filter((r) => tables.has(r.from) && tables.has(r.to)), bySchema, out: outOf, into: intoOf,
    degree: (id) => outOf(id).filter((r) => r.to !== id).length + intoOf(id).filter((r) => r.from !== id).length };
}

/** Das mais ligadas para as menos; empate em ordem alfabética. */
export const byDegree = (m: Model) => (a: string, b: string) => m.degree(b) - m.degree(a) || (a < b ? -1 : 1);

/** Um lugar para onde a busca leva: uma tabela, com ou sem a coluna. */
export type Match = { id: string; column?: string };
export type Found =
  | { kind: "schema"; schema: string }
  | { kind: "table"; id: string }
  /** A mesma coluna em várias tabelas é um resultado só. */
  | { kind: "column"; column: string; ids: string[] };

/**
 * Busca em schemas, tabelas e colunas, nessa ordem. Vários pedaços ("pedido item") têm que aparecer todos. Em cada grupo vêm o
 * nome igual, o que começa igual e o que só contém; no empate, primeiro o que é do schema aberto (`home`).
 */
export function search(m: Model, query: string, home?: string | null): Found[] {
  const q = query.toLowerCase().trim().replace(/\s+/g, " "), parts = q.split(" "), whole = q.replace(/ /g, "_");
  if (q.length < 2) return [];
  const rank = (name: string) => {
    const n = name.toLowerCase(), short = n.slice(n.indexOf("_") + 1);
    return n === whole ? 0 : short === whole ? 1 : n.startsWith(whole) ? 2 : short.startsWith(whole) ? 3 : parts.every((p) => n.includes(p)) ? 4 : 9;
  };
  const away = (id: string) => (home && schemaOf(id) !== home ? 1 : 0), alphabetic = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
  const best = <T>(list: T[], score: (x: T) => number, tie: (a: T, b: T) => number) =>
    list.map((x) => ({ x, s: score(x) })).filter((o) => o.s < 9).sort((a, b) => a.s - b.s || tie(a.x, b.x)).map((o) => o.x);

  const ids = [...m.bySchema.values()].flat(), columns = new Map<string, string[]>();
  for (const id of ids) for (const c of m.tables.get(id)!.columns) push(columns, c.name, id);
  // Com ponto ("iam.pessoa") a pessoa está escrevendo o nome completo.
  const tables = best(ids, (id) => rank(q.includes(".") ? id : nameOf(id)), (a, b) => away(a) - away(b) || alphabetic(nameOf(a), nameOf(b)) || alphabetic(a, b));
  return [
    ...best([...m.bySchema.keys()], (s) => (rank(s) === 4 ? 9 : rank(s)), alphabetic).map((schema): Found => ({ kind: "schema", schema })),
    ...tables.map((id): Found => ({ kind: "table", id })),
    ...best([...columns.keys()], (c) => { const r = rank(c); return r === 1 || r === 3 ? 4 : r; }, (a, b) => columns.get(b)!.length - columns.get(a)!.length || alphabetic(a, b))
      .map((column): Found => ({ kind: "column", column, ids: columns.get(column)!.sort((a, b) => away(a) - away(b) || byDegree(m)(a, b)) })),
  ];
}

/** As tabelas a dois vínculos de distância, em qualquer sentido. */
export function twoAway(m: Model, id: string): string[] {
  const near = (x: string) => [...m.out(x).map((r) => r.to), ...m.into(x).map((r) => r.from)];
  const one = new Set(near(id)), two = new Set([...one].flatMap(near));
  for (const x of [id, ...one]) two.delete(x);
  return [...two].sort();
}

/** Os schemas com mais tabelas: o nome deles sai maior no mapa. */
export const MAIN = 7;
export function mainSchemas(data: SchemaData): string[] {
  const size = new Map<string, number>();
  for (const t of data.tables) size.set(t.schema, (size.get(t.schema) ?? 0) + 1);
  return [...size].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)).slice(0, MAIN).map(([s]) => s);
}
