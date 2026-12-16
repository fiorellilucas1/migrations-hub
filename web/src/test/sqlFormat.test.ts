import { describe, expect, it } from "vitest";
import { formatSql } from "../sqlFormat";

const same = (sql: string) => expect(formatSql(sql)).toBe(sql);

describe("formatSql", () => {
  it("ALTER TABLE: cada ação na sua linha, com recuo", () => {
    expect(formatSql("-- mmmm\nALTER TABLE log.intra ALTER COLUMN  table_id SET DEFAULT 'teste  default';"))
      .toBe("-- mmmm\nALTER TABLE log.intra\n  ALTER COLUMN table_id SET DEFAULT 'teste  default';");
    expect(formatSql('ALTER TABLE IF EXISTS ONLY "a"."b" ADD x numeric(10,2), DROP COLUMN y;'))
      .toBe('ALTER TABLE IF EXISTS ONLY "a"."b"\n  ADD x numeric(10, 2),\n  DROP COLUMN y;');
  });

  it("CREATE TABLE: uma coluna por linha, e comandos separados", () => {
    expect(formatSql("CREATE TABLE a.b (id bigint NOT NULL, v numeric(10, 2) DEFAULT 0, -- valor\n n text, CONSTRAINT pk PRIMARY KEY (id, n)); DROP TABLE x; DROP TABLE y;"))
      .toBe("CREATE TABLE a.b (\n  id bigint NOT NULL,\n  v numeric(10, 2) DEFAULT 0, -- valor\n  n text,\n  CONSTRAINT pk PRIMARY KEY (id, n)\n);\n\nDROP TABLE x;\nDROP TABLE y;");
  });

  it("consulta numa linha só quebra nas cláusulas; a que já tem linhas fica como está", () => {
    expect(formatSql("CREATE OR REPLACE VIEW v AS SELECT a.id, a.x FROM a LEFT JOIN b ON a.id = b.id WHERE a.x BETWEEN 1 AND 2 AND b.y = 'k';"))
      .toBe("CREATE OR REPLACE VIEW v AS\nSELECT a.id, a.x\nFROM a\n  LEFT JOIN b ON a.id = b.id\nWHERE a.x BETWEEN 1 AND 2\n  AND b.y = 'k';");
    expect(formatSql("INSERT INTO cfg.parametro (chave, valor) VALUES ('a', 1) ON CONFLICT (chave) DO UPDATE SET valor = 2;"))
      .toBe("INSERT INTO cfg.parametro (chave, valor)\nVALUES ('a', 1)\nON CONFLICT (chave) DO UPDATE SET valor = 2;");
    same("SELECT a,\n       b\n  FROM t;");
  });

  it("não toca em corpo de função nem em texto", () => {
    same("CREATE FUNCTION f() RETURNS trigger LANGUAGE plpgsql AS $$\nBEGIN\n   NEW.x := 1;   RETURN NEW;\nEND;\n$$;");
    same("COMMENT ON COLUMN a.b IS 'um;  dois (';");
    same("GRANT SELECT ON a TO b;");
  });

  it("o que não entende volta igual", () => {
    same("ALTER TABLE a  ADD b text DEFAULT 'sem fim;");
    same("CREATE TABLE a  (id int;");
    same("\\restrict abc\nALTER TABLE a  ADD b int;");
    same("");
  });

  it("formatar de novo não muda nada", () => {
    for (const s of ["ALTER TABLE a ADD b int, ADD c int; DROP TABLE x;", "CREATE TABLE a (id int, b text) PARTITION BY RANGE (id);",
      "CREATE TABLE a (\n  -- chave\n  id int, /* x */ b text);"]) {
      const once = formatSql(s);
      expect(formatSql(once)).toBe(once);
    }
  });
});
