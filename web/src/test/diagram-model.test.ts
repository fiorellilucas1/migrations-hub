import { describe, expect, it } from "vitest";
import { layoutMap } from "../diagram/layout";
import { buildModel, readSchema, search, tablesByKind, type Found } from "../diagram/model";
import type { ScopeSchema } from "../types";

const column = (name: string, pk = false) => ({ name, type: "bigint", nullable: !pk, default: null, primary_key: pk, identity: false });
/** `{ "iam.pessoa": ["iam.cidade"] }`: cada tabela com uma FK `<tabela>_id` para cada uma da lista. */
function read(tables: Record<string, string[]>) {
  const names = [...new Set(Object.keys(tables).map((id) => id.split(".")[0]))];
  return readSchema({ scope: "whitelabel", main_version: 1, baseline: "v0", taken_at: "2026-12-28T12:00:00Z", schemas: names.map((name) => ({ name,
    tables: Object.entries(tables).filter(([id]) => id.startsWith(`${name}.`)).map(([id, to]) => ({ name: id.split(".")[1], indexes: [],
      columns: [column("id", true), ...to.map((t) => column(`${t.split(".")[1]}_id`))],
      foreign_keys: to.map((t) => ({ name: `fk_${t}`, columns: [`${t.split(".")[1]}_id`], references_table: t, references_columns: ["id"] })) })) })) } as unknown as ScopeSchema);
}
const show = (list: Found[]) => list.map((f) => (f.kind === "schema" ? `[${f.schema}]` : f.kind === "table" ? f.id : `${f.column} (${f.ids.length})`));

// Duas tabelas centrais, cada uma com as suas, ligadas entre si; uma corrente; e uma solta.
const tables: Record<string, string[]> = { "a.pessoa": [], "a.contrato": ["a.pessoa"], "a.solta": [], "a.c1": ["a.c2"], "a.c2": ["a.c3"], "a.c3": ["a.c4"], "a.c4": ["a.c5"], "a.c5": [], "b.fora": ["a.pessoa"] };
for (let i = 0; i < 8; i++) { tables[`a.p${i}`] = ["a.pessoa"]; tables[`a.k${i}`] = i % 2 ? ["a.contrato", "a.pessoa"] : ["a.contrato"]; }

describe("schema inteiro", () => {
  const model = buildModel(readSchemaOnce()), map = layoutMap(model, "a");
  function readSchemaOnce() { return read(tables); }

  it("mostra cada tabela uma vez, com folga entre os cartões", () => {
    expect(map.cards.map((c) => c.id).sort()).toEqual(Object.keys(tables).filter((id) => id.startsWith("a.")).sort());
    map.cards.forEach((a, i) => { for (const b of map.cards.slice(i + 1)) {
      const dx = Math.max(a.x, b.x) - Math.min(a.x + a.w, b.x + b.w), dy = Math.max(a.y, b.y) - Math.min(a.y + a.h, b.y + b.h);
      expect(Math.max(dx, dy), `${a.id} e ${b.id}`).toBeGreaterThanOrEqual(24);
    } });
  });

  it("as setas são retas em ângulo e não passam por cima de outra tabela", () => {
    expect(map.arrows.length).toBeGreaterThan(15);
    for (const { relation, points } of map.arrows) for (let i = 1; i < points.length; i++) {
      const [[x1, y1], [x2, y2]] = [points[i - 1], points[i]];
      expect(Math.min(Math.abs(x1 - x2), Math.abs(y1 - y2))).toBeLessThan(0.01);
      for (const c of map.cards) if (c.id !== relation.from && c.id !== relation.to)
        expect(Math.max(x1, x2) > c.x + 1 && Math.min(x1, x2) < c.x + c.w - 1 && Math.max(y1, y2) > c.y + 1 && Math.min(y1, y2) < c.y + c.h - 1, `${relation.from} sobre ${c.id}`).toBe(false);
    }
  });

  it("a FK sem seta à vista escreve para onde vai, e toda ligação aparece de um jeito ou de outro", () => {
    const row = (id: string, name: string) => map.cards.find((c) => c.id === id)!.rows.find((r) => r.name === name)!;
    expect(row("a.k1", "pessoa_id")).toMatchObject({ to: "a.pessoa", type: "→ pessoa" });
    expect(row("a.k1", "contrato_id").to).toBeUndefined();
    const drawn = new Set(map.arrows.map((a) => a.relation));
    for (const r of model.relations.filter((r) => r.from.startsWith("a."))) expect(drawn.has(r) || row(r.from, r.column).to === r.to, `${r.from}.${r.column}`).toBe(true);
  });

  it("nenhuma tabela ligada fica sozinha, nem no fim de uma corrente comprida", () => {
    const touched = new Set(map.arrows.flatMap((a) => [a.relation.from, a.relation.to]));
    expect(map.cards.map((c) => c.id).filter((id) => !touched.has(id))).toEqual(["a.solta"]);
    expect(map.loose!.n).toBe(1);
  });
});

it("só é ligação o que é FK no banco: nome de coluna parecido não vale", () => {
  const raw = read({ "a.contrato": [], "a.pagamento": ["a.contrato"], "a.nota": [] });
  const table = (id: string) => raw.tables.find((t) => t.id === id)!;
  expect(raw.relations.map((r) => `${r.from} > ${r.to}`)).toEqual(["a.pagamento > a.contrato"]);
  const again = readSchema({ schemas: [{ name: "a", tables: ["contrato", "nota"].map((name) => ({ name, indexes: [], foreign_keys: [], columns: [column("id", true), ...(name === "nota" ? [column("contrato_id")] : [])] })) }] } as unknown as ScopeSchema);
  expect(table("a.nota")).toBeDefined();
  expect(again.relations).toEqual([]);
});

describe("busca do diagrama", () => {
  const data = read({ "iam.pessoa": [], "iam.pessoa_tipo": [], "fin.base_pessoa": [], "fin.conta": ["iam.pessoa"], "fin.boleto": ["iam.pessoa"], "log.catalogo": [], "log.erro": [] }), model = buildModel(data);

  it("separa schemas, tabelas e colunas; a coluna repetida é um resultado só", () => {
    expect(show(search(model, "pessoa"))).toEqual(["iam.pessoa", "fin.base_pessoa", "iam.pessoa_tipo", "pessoa_id (2)"]);
  });
  it("o nome mais parecido vem antes, mesmo de outro schema", () => {
    expect(show(search(model, "pessoa", "fin"))[0]).toBe("iam.pessoa");
  });
  it("o nome do schema não traz as tabelas dele, a não ser com o ponto", () => {
    expect(show(search(model, "log"))).toEqual(["[log]", "log.catalogo"]);
    expect(show(search(model, "log."))).toEqual(["log.catalogo", "log.erro"]);
  });
  it("espaço vale como sublinhado, e maiúscula não importa", () => {
    expect(show(search(model, "BASE PESSOA"))).toEqual(["fin.base_pessoa"]);
  });
});

describe("esconder tabelas", () => {
  const data = read({ "a.pessoa": [], "a.conta": ["a.pessoa"], "a.conta_bkp": ["a.pessoa"], "a.tmp_carga": [], "a.template": [], "a.contest": [], "a.login": [], "a.log_acesso": [], "a.migrations": [], "teste_x.nada": [] }), kinds = tablesByKind(data);
  const of = (k: Parameters<typeof kinds.get>[0]) => [...kinds.get(k)!].sort();

  it("reconhece o tipo pelo pedaço inteiro do nome", () => {
    expect(of("backup")).toEqual(["a.conta_bkp"]);
    expect(of("temp")).toEqual(["a.tmp_carga"]);
    expect(of("log")).toEqual(["a.log_acesso"]);
    expect(of("migration")).toEqual(["a.migrations"]);
    expect(of("test")).toEqual(["teste_x.nada"]);
    expect(of("loose")).toContain("a.template");
    expect(of("loose")).not.toContain("a.conta");
  });
  it("a escondida sai com as ligações dela", () => {
    const m = buildModel(data, { hidden: kinds.get("backup") });
    expect(m.tables.has("a.conta_bkp")).toBe(false);
    expect(m.degree("a.pessoa")).toBe(1);
  });
});
