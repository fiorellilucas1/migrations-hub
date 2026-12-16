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

  it("função numa linha só: cabeçalho em partes e corpo plpgsql identado", () => {
    expect(formatSql("CREATE FUNCTION a.f(x int, y text) RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $$ DECLARE n int := 0; BEGIN IF NEW.v > 100 THEN NEW.s := 'a;  b'; ELSIF NEW.v IS NULL THEN RETURN NULL; ELSE NEW.s := CASE WHEN n = 0 THEN 'x' ELSE 'y' END; END IF; RETURN NEW; END; $$;"))
      .toBe(`CREATE FUNCTION a.f(x int, y text)
  RETURNS trigger
  LANGUAGE plpgsql
  SECURITY DEFINER
AS $$
DECLARE
  n int := 0;
BEGIN
  IF NEW.v > 100 THEN
    NEW.s := 'a;  b';
  ELSIF NEW.v IS NULL THEN
    RETURN NULL;
  ELSE
    NEW.s := CASE WHEN n = 0 THEN 'x' ELSE 'y' END;
  END IF;
  RETURN NEW;
END;
$$;`);
  });

  it("DO com laço, CASE, bloco de dentro e EXCEPTION", () => {
    expect(formatSql("DO $$ DECLARE r record; BEGIN FOR r IN SELECT id FROM t LOOP CASE r.id WHEN 1 THEN PERFORM f(1); ELSE NULL; END CASE; BEGIN DELETE FROM t WHERE id = r.id; EXCEPTION WHEN no_data_found OR others THEN RAISE EXCEPTION 'x'; WHEN unique_violation THEN NULL; END; END LOOP; END $$;"))
      .toBe(`DO $$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT id FROM t LOOP
    CASE r.id
      WHEN 1 THEN
        PERFORM f(1);
      ELSE
        NULL;
    END CASE;
    BEGIN
      DELETE FROM t WHERE id = r.id;
    EXCEPTION
      WHEN no_data_found OR others THEN
        RAISE EXCEPTION 'x';
      WHEN unique_violation THEN
        NULL;
    END;
  END LOOP;
END
$$;`);
  });

  it("laço com rótulo", () => {
    expect(formatSql("DO $$ BEGIN <<fora>> LOOP EXIT fora; END LOOP fora; END $$;"))
      .toBe("DO $$\nBEGIN\n  <<fora>>\n  LOOP\n    EXIT fora;\n  END LOOP fora;\nEND\n$$;");
  });

  it("gatilho: quando, para cada linha e o que executa em linhas próprias", () => {
    expect(formatSql("CREATE TRIGGER tg BEFORE INSERT OR UPDATE ON a.t FOR EACH ROW WHEN (NEW.x > 0) EXECUTE FUNCTION a.f();"))
      .toBe("CREATE TRIGGER tg\n  BEFORE INSERT OR UPDATE ON a.t\n  FOR EACH ROW\n  WHEN (NEW.x > 0)\n  EXECUTE FUNCTION a.f();");
  });

  it("corpo que não é plpgsql, com comentário ou com bloco aberto fica como está", () => {
    for (const body of ["$$ BEGIN /* a */  NULL; END; $$", "$$ BEGIN IF x THEN  NULL; END; $$", "$$ BEGIN NULL;  END; NULL; $$"]) {
      same(`DO ${body};`);
    }
    expect(formatSql("CREATE FUNCTION f() RETURNS int AS $$ SELECT  1 $$ LANGUAGE sql;"))
      .toBe("CREATE FUNCTION f()\n  RETURNS int\nAS $$ SELECT  1 $$ LANGUAGE sql;");
  });

  it("não toca em função já escrita em várias linhas nem em texto", () => {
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
      "DO $$ BEGIN LOOP EXIT; END LOOP; END $$;",
      "CREATE FUNCTION f() RETURNS trigger AS $$ BEGIN RETURN NEW; END $$ LANGUAGE plpgsql; CREATE TRIGGER t AFTER DELETE ON a EXECUTE FUNCTION f();",
      "CREATE TABLE a (\n  -- chave\n  id int, /* x */ b text);"]) {
      const once = formatSql(s);
      expect(formatSql(once)).toBe(once);
    }
  });
});
