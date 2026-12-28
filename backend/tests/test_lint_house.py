"""Regras da casa do linter (app/checker/house.py): leitura do SQL e cada tipo de regra. Sem banco."""
import pytest

from app import lint_guided, lint_rules
from app.checker import house
from app.checker import lint as lint_mod


def rule(target, kind, pattern, **over):
    return {"key": "casa-x", "name": "Regra", "target": target, "kind": kind, "pattern": pattern, "message": "",
            "level": "warning", **over}


def objs(sql):
    return [(o.target, o.name, o.table) for s in house.statements(sql) for o in house.objects(s)]


def flagged(sql, *rules):
    return [f["message"] for f in house.run(sql, list(rules))]


@pytest.mark.parametrize("sql, expected", [
    ('CREATE TABLE iam."Member" (id bigint, valor numeric(10,2) DEFAULT 1)',
     [("table", "Member", None), ("column", "id", "Member"), ("column", "valor", "Member")]),
    ("CREATE TABLE IF NOT EXISTS Foo (id int CONSTRAINT pk_foo PRIMARY KEY, CONSTRAINT fk_foo_a FOREIGN KEY (a) "
     "REFERENCES b (id), CONSTRAINT uq_foo UNIQUE (a), CONSTRAINT ck_foo CHECK (a > 1))",
     [("table", "foo", None), ("column", "id", "foo"), ("primary_key", "pk_foo", "foo"),
      ("foreign_key", "fk_foo_a", "foo"), ("unique", "uq_foo", "foo"), ("check", "ck_foo", "foo")]),
    ("ALTER TABLE ONLY iam.member ADD email VARCHAR(255), ADD COLUMN IF NOT EXISTS b int, ADD CONSTRAINT ck CHECK (b>1)",
     [("column", "email", "member"), ("column", "b", "member"), ("check", "ck", "member")]),
    ("ALTER TABLE iam.member RENAME TO pessoa; ALTER TABLE iam.member RENAME nome TO name",
     [("table", "pessoa", None), ("column", "name", "member")]),
    ("CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS ix_a ON ONLY iam.member (lower(name))", [("index", "ix_a", "member")]),
    ("CREATE INDEX ON iam.member (name)", []),
    ("CREATE TRIGGER t BEFORE UPDATE OF a, b ON iam.member FOR EACH ROW EXECUTE FUNCTION f()", [("trigger", "t", "member")]),
    ("CREATE OR REPLACE FUNCTION iam.f(a int) RETURNS int LANGUAGE sql AS $x$ SELECT 1; $x$", [("function", "f", None)]),
    ("CREATE FUNCTION f() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$", [("trigger_function", "f", None)]),
    ("CREATE MATERIALIZED VIEW a.v AS SELECT 1; CREATE PROCEDURE a.p() LANGUAGE sql AS ''; CREATE SEQUENCE s; "
     "CREATE TYPE t AS ENUM ('a'); CREATE SCHEMA x",
     [("view", "v", None), ("procedure", "p", None), ("sequence", "s", None), ("type", "t", None), ("schema", "x", None)]),
    ("ALTER INDEX iam.a RENAME TO b; DROP TABLE x; SELECT 1", [("index", "b", None)]),
])
def test_objetos(sql, expected):
    assert objs(sql) == expected


def test_comandos_ignoram_ponto_e_virgula_de_texto_comentario_e_corpo():
    sql = """-- a; b
SELECT 'x;y', "c;d" /* e; f */;
CREATE FUNCTION f() RETURNS int BEGIN ATOMIC SELECT CASE WHEN true THEN 1 END; SELECT 2; END;
SELECT 3"""
    assert [s.code.split()[0] for s in house.statements(sql)] == ["SELECT", "CREATE", "SELECT"]


def test_nome():
    snake = rule("table", "name", "[a-z][a-z0-9_]*", message="Use snake_case.")
    assert flagged('CREATE TABLE iam."MemberLogin" (id int)', snake) == ["Regra (tabela MemberLogin): Use snake_case."]
    assert flagged("CREATE TABLE iam.MemberLogin (id int)", snake) == []       # sem aspas o Postgres deixa minúsculo
    trg = rule("trigger", "name", "trg_{tabela}_.+")
    ok = "CREATE TRIGGER trg_member_upd BEFORE UPDATE ON iam.member EXECUTE FUNCTION f()"
    assert flagged(ok, trg) == []
    assert flagged(ok.replace("trg_member_upd", "trg_outra_upd"), trg) == ["Regra (trigger trg_outra_upd)"]
    # A tabela entra como texto, não como expressão; e sem tabela no comando não dá para conferir.
    assert flagged('CREATE INDEX ix_axb_c ON "a.b" (c)', rule("index", "name", "ix_{tabela}_c")) != []
    assert flagged("ALTER INDEX a RENAME TO b", rule("index", "name", "ix_{tabela}_.+")) == []


def test_trecho_obrigatorio_e_proibido():
    fn = "CREATE FUNCTION f() RETURNS int LANGUAGE plpgsql {} AS $$ BEGIN -- SECURITY DEFINER\n RETURN 1; {} END $$"
    need = rule("function", "require", "SET search_path")
    assert flagged(fn.format("", ""), need) == ["Regra (function f)"]
    assert flagged(fn.format("set\n  search_path = iam", ""), need) == []
    assert flagged("-- autor: ana\n" + fn.format("", ""), rule("function", "require", "autor: ")) == []
    ban = rule("function", "forbid", "SECURITY DEFINER")
    assert flagged(fn.format("", ""), ban) == []                               # só no comentário do corpo
    assert flagged(fn.format("SECURITY DEFINER", ""), ban) == ["Regra (function f)"]
    assert flagged("ALTER FUNCTION f() RENAME TO g", need) == []               # renomear só confere o nome
    assert flagged("SELECT 1; GRANT SELECT ON t\nTO public", rule("any", "forbid", "^GRANT .* TO PUBLIC")) != []


def test_nivel():
    sql = "CREATE TABLE a (id int)"
    assert house.run(sql, [rule("table", "name", "x", level="off")]) == []
    assert house.run(sql, [rule("table", "name", "x", level="error")])[0]["level"] == "error"


def test_padrao_lento_vira_erro_com_o_nome_da_regra(monkeypatch):
    with pytest.raises(house.HouseRulesError, match="Regra.*demorou"):
        house.run(f"CREATE TABLE {'a' * 50}1 (id int)", [rule("table", "name", "(a+)+b")])


@pytest.mark.parametrize("target, kind, pattern, ok", [
    ("table", "name", "a+", True), ("trigger", "name", "trg_{tabela}", True), ("any", "forbid", "x", True),
    ("table", "name", "(", False), ("table", "name", "{tabela}", False), ("function", "require", "{tabela}", False),
    ("any", "name", "x", False), ("column", "forbid", "x", False),
])
def test_regra_aceita(target, kind, pattern, ok):
    assert (house.problem(target, kind, pattern) is None) is ok


def test_catalogo_e_comando_do_squawk():
    assert len(lint_rules.SQUAWK_RULES) == len(set(lint_rules.SQUAWK_RULES))
    assert all(lint_rules.DEFAULTS[k] in lint_rules.allowed(k) for k in lint_rules.DEFAULTS)
    cfg = lint_rules.LintConfig({"ban-revoke": "error", "renaming-column": "off", "irreversible": "error"})
    cmd = lint_mod.squawk_command("SELECT 1", "16", cfg)
    exclude, include = (next(c for c in cmd if c.startswith(f"--{x}=")).split("=")[1].split(",") for x in ("exclude", "include"))
    assert "renaming-column" in exclude and "ban-revoke" in include and not set(exclude) & set(include)
    assert lint_mod._own_rules("DROP TABLE a", cfg)[0].level == "error"
    assert cfg.level("regra-de-um-squawk-novo") == "warning"


# --- regras montadas na tela --------------------------------------------------------------------------------------

def guided(target, kind, **params):
    assert house.guided_problem(target, kind, params) is None
    return rule(target, kind, "", params=params)


PEDIDO = ("CREATE TABLE iam.pedido (id bigint PRIMARY KEY, nome varchar(20), aprovado_at timestamp, "
          "n numeric(10,2) CHECK (n > 0), m int, CONSTRAINT fk_a FOREIGN KEY (m) REFERENCES t (id));")
CREATED = guided("table", "columns", columns=["created_at", "created_by"])
COMMANDS = guided("any", "no_blocks", items=list(house.ANY_ITEMS))


@pytest.mark.parametrize("sql, rules, expected", [
    (PEDIDO, CREATED, ["Tabela pedido: faltam as colunas created_at e created_by"]),
    (PEDIDO + "ALTER TABLE iam.pedido ADD created_at timestamptz, ADD created_by bigint", CREATED, []),
    ("CREATE TABLE a AS SELECT 1; CREATE TABLE b (LIKE c); CREATE TABLE d PARTITION OF e DEFAULT", CREATED, []),
    ("CREATE TABLE a (id int)", guided("table", "has_pk"), ["Tabela a: não tem chave primária"]),
    ("CREATE TABLE a (id int); ALTER TABLE a ADD PRIMARY KEY (id)", guided("table", "has_pk"), []),
    ("CREATE TABLE a (id int)", guided("table", "has_comment"), ["Tabela a: falta o COMMENT ON TABLE"]),
    ("CREATE TABLE a (id int); COMMENT ON TABLE a IS 'x'", guided("table", "has_comment"), []),
    (PEDIDO, guided("column", "type_by_name", suffix="_at", type="timestamptz"),
     ["Coluna aprovado_at: deveria ser timestamptz, é timestamp"]),
    ("ALTER TABLE a ALTER COLUMN x_at TYPE timestamp with time zone USING x_at::timestamptz",
     guided("column", "type_by_name", suffix="_at", type="timestamptz"), []),
    (PEDIDO, guided("column", "no_types", types=["varchar"]), ["Coluna nome: o tipo varchar não é usado aqui"]),
    (PEDIDO, guided("constraint", "named"), ["Chave primária em pedido: escreva o nome com CONSTRAINT",
                                             "Check em pedido: escreva o nome com CONSTRAINT"]),
    ("CREATE INDEX idx ON a.b (x); CREATE UNIQUE INDEX uq_b_x ON a.b (x)", guided("index", "format", prefixes=["ix", "uq"], with_table=True),
     ["Índice idx: comece com ix_b_ ou uq_b_, em minúsculas"]),
    ("CREATE VIEW v AS SELECT id, b.* FROM b", guided("view", "no_star"), ["View v: use a lista de colunas no lugar do *"]),
    ("CREATE VIEW v AS SELECT count(*), 2 * 3 FROM b", guided("view", "no_star"), []),
    ("CREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'", guided("function", "blocks", items=["search_path", "exception"]),
     ["Function f: falta search_path fixo e bloco EXCEPTION"]),
    ("CREATE TRIGGER t BEFORE UPDATE ON a EXECUTE FUNCTION f()", guided("any", "no_blocks", items=["dynamic_sql"]), []),
    ("UPDATE a SET x = (SELECT 1 FROM b WHERE c); WITH q AS (SELECT 1) DELETE FROM a; DELETE FROM a WHERE b", COMMANDS,
     ["Comando: não pode ter UPDATE sem WHERE", "Comando: não pode ter DELETE sem WHERE"]),
])
def test_regra_montada(sql, rules, expected):
    assert flagged(sql, rules) == expected


@pytest.mark.parametrize("target, kind, params", [
    ("column", "columns", {"columns": ["a"]}), ("table", "columns", {"columns": []}), ("table", "columns", {"columns": ["A b"]}),
    ("table", "has_pk", {"x": 1}), ("table", "format", {"prefixes": ["a"], "with_table": True}),
    ("index", "format", {"prefixes": ["ix_"]}), ("column", "type_by_name", {"suffix": "_at"}), ("any", "no_blocks", {"items": "x"}),
])
def test_regra_montada_recusada(target, kind, params):
    assert house.guided_problem(target, kind, params)


def test_toda_conferencia_tem_frase_e_exemplo_que_o_motor_confirma():
    params = {"columns": {"columns": ["created_at", "created_by"]}, "type_by_name": {"suffix": "_at", "type": "timestamptz"},
              "no_types": {"types": ["money", "numeric"]}, "format": {"prefixes": ["ab", "cd"]},
              "blocks": {"items": [*house.BLOCK_ITEMS, "PERFORM x()"]}, "no_blocks": {"items": [*house.NO_BLOCK_ITEMS]}}
    names = []
    for target, kinds in house.KINDS.items():
        for kind in kinds:
            p = {"items": [*house.ANY_ITEMS]} if target == "any" else params.get(kind, {})
            names.append(lint_guided.sentence(target, kind, p))
            ex = lint_guided.example(target, kind, p)
            assert ex["ok"] and ex["bad"] and ex["why"], (target, kind)
    assert len(names) == len(set(names)) and "Toda tabela precisa ter as colunas created_at e created_by" in names


def test_o_titulo_da_requisicao_nao_conta_como_comentario_da_function():
    sql = "-- Cria a function\nCREATE FUNCTION f() RETURNS int LANGUAGE sql AS 'SELECT 1'"
    cfg = lint_rules.LintConfig({k: "off" for k in lint_rules.DEFAULTS}, [guided("function", "blocks", items=["header_comment"])])
    assert [f["message"] for f in house.run(lint_mod._without_title(sql), cfg.house)] == ["Function f: falta comentário no topo"]
