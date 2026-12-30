import { describe, expect, it } from "vitest";
import { layoutCloud } from "../diagram/cloud";
import { buildModel, mainSchemas, readSchema } from "../diagram/model";
import type { ScopeSchema } from "../types";

const column = (name: string, pk = false) => ({ name, type: "bigint", nullable: !pk, default: null, primary_key: pk, identity: false });
/** `sizes[i]` tabelas no schema `s<i>`: cada uma com PK e uma FK para a primeira do schema seguinte. */
function scope(sizes: number[]): ScopeSchema {
  const schemas = sizes.map((n, s) => ({ name: `s${s}`, tables: Array.from({ length: n }, (_, i) => ({
    name: `t${i}`, indexes: [], columns: [column("id", true), column("dono_id"), column("nome")],
    foreign_keys: [{ name: "fk", columns: ["dono_id"], references_table: `s${(s + 1) % sizes.length}.t0`, references_columns: ["id"] }] })) }));
  return { scope: "whitelabel", main_version: 1, baseline: "v0", taken_at: "2026-12-28T12:00:00Z", schemas } as unknown as ScopeSchema;
}
const read = (sizes: number[]) => { const data = readSchema(scope(sizes)), model = buildModel(data); return { data, model, cloud: layoutCloud(model, mainSchemas(data)) }; };
const SIZES = [40, 35, 30, 25, 20, 15, 10, 4, 2, 1];

describe("mapa de pontos", () => {
  it("põe um ponto por tabela, sem um em cima do outro", () => {
    const { data, cloud } = read(SIZES), dots = cloud.groups.flatMap((g) => g.tables);
    expect(dots.map((d) => d.id).sort()).toEqual(data.tables.map((t) => t.id).sort());
    dots.forEach((a, i) => { for (const b of dots.slice(i + 1)) expect(Math.hypot(a.x - b.x, a.y - b.y)).toBeGreaterThan(a.r + b.r); });
  });

  it("a tabela com mais ligações tem o ponto maior", () => {
    const tables = read(SIZES).cloud.groups.find((g) => g.schema === "s1")!.tables;
    expect([...tables].sort((a, b) => b.r - a.r)[0].id).toBe("s1.t0");
  });

  it("marca os 7 schemas com mais tabelas: o nome deles sai maior", () => {
    expect(read(SIZES).cloud.groups.filter((g) => g.main).map((g) => g.schema).sort()).toEqual(["s0", "s1", "s2", "s3", "s4", "s5", "s6"]);
  });

  it("coluna não entra no mapa: com mais colunas nas tabelas, o desenho é o mesmo", () => {
    const raw = scope(SIZES), wide = structuredClone(raw);
    for (const s of wide.schemas) for (const table of s.tables) table.columns.push(...Array.from({ length: 9 }, (_, i) => ({ ...column(`extra_${i}`), ordinal: 10 + i }) as unknown as (typeof table.columns)[number]));
    const draw = (r: ScopeSchema) => { const data = readSchema(r); return layoutCloud(buildModel(data), mainSchemas(data)); };
    expect(draw(wide)).toEqual(draw(raw));
  });

  it("os schemas ficam juntos no meio, inclusive os pequenos, e a massa cinza em volta", () => {
    const { groups, field } = read(SIZES).cloud, far = (p: { x: number; y: number }) => Math.hypot(p.x, p.y), edge = Math.max(...field.map(far));
    expect(field.length).toBeGreaterThan(500);
    for (const g of groups) {
      const others = groups.filter((o) => o !== g).flatMap((o) => o.tables);
      expect(Math.min(...g.tables.flatMap((a) => others.map((b) => Math.hypot(a.x - b.x, a.y - b.y))))).toBeLessThan(110);
      expect(Math.max(...g.tables.map(far))).toBeLessThan(edge);
      for (const p of [...g.tables, ...g.grain]) expect(Math.min(...field.map((f) => Math.hypot(f.x - p.x, f.y - p.y)))).toBeGreaterThan(12);
    }
  });

  it("os schemas ficam centralizados no planeta: a sobra de cinza é parecida dos quatro lados", () => {
    const { groups, field } = read(SIZES).cloud, dots = groups.flatMap((g) => [...g.tables, ...g.loose]), edge = Math.max(...field.map((p) => Math.hypot(p.x, p.y)));
    const reach = [(p: { x: number; y: number }) => p.x, (p: { x: number; y: number }) => -p.x, (p: { x: number; y: number }) => p.y, (p: { x: number; y: number }) => -p.y].map((f) => Math.max(...dots.map(f)));
    expect((Math.max(...reach) - Math.min(...reach)) / edge).toBeLessThan(0.15);
  });

  it("um schema pequeno fica do lado de quem ele se liga", () => {
    const { groups } = read(SIZES).cloud, gap = (a: string, b: string) => { const at = (s: string) => groups.find((g) => g.schema === s)!.tables; return Math.min(...at(a).flatMap((p) => at(b).map((q) => Math.hypot(p.x - q.x, p.y - q.y)))); };
    // s7 (4 tabelas) aponta para s8, e s6 aponta para s7
    const order = groups.map((g) => g.schema).filter((s) => s !== "s7").sort((a, b) => gap("s7", a) - gap("s7", b));
    expect(Math.min(order.indexOf("s6"), order.indexOf("s8"))).toBeLessThan(3);
  });

  it("a tabela sem nenhuma ligação fica em volta do schema dela, e um schema só de soltas fica no meio dos outros", () => {
    const raw = scope(SIZES);
    for (const s of [0, 3]) for (const t of raw.schemas[s].tables.slice(-3)) t.foreign_keys = [];
    raw.schemas.push({ name: "solto", tables: [{ ...raw.schemas[0].tables[39], name: "a" }] } as unknown as (typeof raw.schemas)[number]);
    const data = readSchema(raw), model = buildModel(data), { groups, field } = layoutCloud(model, mainSchemas(data)), of = (s: string) => groups.find((g) => g.schema === s)!;
    expect(of("s0").loose.map((d) => d.id).sort()).toEqual(["s0.t37", "s0.t38", "s0.t39"]);
    expect(of("solto").tables.map((d) => d.id)).toEqual(["solto.a"]);
    const dots = groups.flatMap((g) => [...g.tables, ...g.loose].map((d) => ({ ...d, schema: g.schema })));
    expect(dots).toHaveLength(data.tables.length);
    dots.forEach((a, i) => { for (const b of dots.slice(i + 1)) expect(Math.hypot(a.x - b.x, a.y - b.y), `${a.id} e ${b.id}`).toBeGreaterThan(a.r + b.r); });
    for (const d of groups.flatMap((g) => g.loose)) {
      const near = dots.filter((o) => o.id !== d.id).sort((a, b) => Math.hypot(a.x - d.x, a.y - d.y) - Math.hypot(b.x - d.x, b.y - d.y));
      expect(near[0].schema, d.id).toBe(d.id.split(".")[0]);
    }
    const edge = Math.max(...field.map((p) => Math.hypot(p.x, p.y))), [solo] = of("solto").tables;
    expect(Math.hypot(solo.x, solo.y)).toBeLessThan(edge * 0.8);
  });

  it("o mapa é um disco fechado: a massa cinza chega na borda em todas as direções", () => {
    const { field, box } = read(SIZES).cloud, edge = Math.max(...field.map((p) => Math.hypot(p.x, p.y)));
    const reach = Array.from({ length: 24 }, () => 0);
    for (const p of field) { const i = Math.floor((Math.atan2(p.y, p.x) / (2 * Math.PI) + 0.5) * 24) % 24; reach[i] = Math.max(reach[i], Math.hypot(p.x, p.y)); }
    expect(Math.min(...reach)).toBeGreaterThan(edge * 0.93);
    expect((box.x2 - box.x) / (box.y2 - box.y)).toBeCloseTo(1, 1);
  });

  it("num escopo com poucas tabelas não desenha a massa cinza", () => {
    expect(read([2]).cloud.field).toEqual([]);
  });

  it("dá sempre o mesmo desenho", () => {
    const { data, cloud } = read(SIZES);
    expect(layoutCloud(buildModel(data), mainSchemas(data))).toEqual(cloud);
  });

  it.each([[[1]], [[2, 1]], [[1, 1, 1, 1, 1, 1, 1, 1, 1]], [[120]]])("aguenta um escopo de tamanho %j", (sizes) => {
    const dots = read(sizes).cloud.groups.flatMap((g) => g.tables);
    expect(dots).toHaveLength(sizes.reduce((a, b) => a + b, 0));
    expect(dots.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))).toBe(true);
  });

  it("sem tabela nenhuma não quebra", () => {
    const { data } = read([3]);
    expect(layoutCloud(buildModel(data, { ownOnly: true }), mainSchemas(data)).groups).toEqual([]);
  });
});
