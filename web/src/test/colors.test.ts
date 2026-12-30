import { describe, expect, it } from "vitest";
import { colorGap, GRAY, inkOf, schemaColors } from "../diagram/colors";
import type { SchemaData } from "../diagram/model";

/** Só o que as cores usam: os schemas, na ordem em que apareceram. */
const data = (order: string[], now = order) => ({ order, tables: now.map((schema) => ({ id: `${schema}.t`, schema })) }) as unknown as SchemaData;
const SCHEMAS = ["acesso", "catalogo", "clientes", "conteudo", "financeiro", "pedidos", "entregas", "fiscal", "integracao", "relatorios", "suporte", "agenda", "avisos", "auditoria", "parametros",
  "enquetes", "idiomas", "parceiros", "filas", "lojas", "mapas", "testes_ab"];
const closest = (colors: string[]) => Math.min(...colors.flatMap((a, i) => colors.slice(i + 1).map((b) => colorGap(a, b))));

describe("cores dos schemas", () => {
  it("todo schema tem cor, nenhuma repetida nem parecida com outra", () => {
    const colors = [...schemaColors(data(SCHEMAS)).values()];
    expect(colors).toHaveLength(22);
    expect(closest(colors)).toBeGreaterThan(0.07);
  });

  it("o cinza é só do granulado: nenhum schema chega perto dele", () => {
    for (const color of schemaColors(data(SCHEMAS)).values()) expect(colorGap(color, GRAY)).toBeGreaterThan(0.08);
  });

  it("um schema novo ganha uma cor longe das que já existem, sempre a mesma", () => {
    for (const name of ["cupons", "aaa_novo", "frete", "zeta", "loja2"]) {
      const colors = schemaColors(data([...SCHEMAS, name])), own = colors.get(name)!;
      for (const [schema, color] of colors) if (schema !== name) expect(colorGap(own, color)).toBeGreaterThan(0.06);
      expect(schemaColors(data([...SCHEMAS, name])).get(name)).toBe(own);
    }
  });

  it("ninguém troca de cor: nem quando entra um schema novo, nem quando outro sai do banco", () => {
    const before = schemaColors(data(SCHEMAS)), after = schemaColors(data([...SCHEMAS, "aaa_novo", "outro"], [...SCHEMAS.filter((s) => s !== "fiscal"), "aaa_novo", "outro"]));
    for (const schema of SCHEMAS) expect(after.get(schema)).toBe(before.get(schema));
  });

  it("aguenta muito schema sem repetir cor", () => {
    const colors = [...schemaColors(data(Array.from({ length: 60 }, (_, i) => `schema_${i}`))).values()];
    expect(new Set(colors).size).toBe(60);
  });

  it("o nome do schema usa um tom que dá para ler nos dois temas", () => {
    expect(inkOf("light-dark(#ffe000, #1a1aff)")).toMatch(/^light-dark\(#[0-9a-f]{6}, #[0-9a-f]{6}\)$/);
    expect(inkOf("light-dark(#ffe000, #1a1aff)")).not.toBe("light-dark(#ffe000, #1a1aff)");
  });
});
