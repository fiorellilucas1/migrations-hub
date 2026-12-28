"""Partes puras do checker: lint, divisão de comandos, extração do SQL do changeset e normalização do dump.

Os testes do Squawk só rodam onde o binário existe (imagem do checker); no container da API são pulados.
"""
import shutil

import pytest

from app.lint_rules import SQUAWK_RULES, LintConfig
from app.checker import lint as lint_mod
from app.checker.liquibase import changeset_rollback_sql, changeset_sql
from app.checker.lint import ERROR, WARNING, SquawkError, lint, split_statements
from app.checker.schema import canonical, diff, diff_summary, normalize

needs_squawk = pytest.mark.skipif(shutil.which("squawk") is None, reason="squawk só existe na imagem do checker")


def rules(sql):
    return [(f.rule, f.level) for f in lint(sql, "16")]


# --- split_statements ------------------------------------------------------

def test_split_respeita_aspas_dollar_e_comentarios():
    sql = """ALTER TABLE a ADD x text DEFAULT 'a;b';
-- comentário; com ponto e vírgula
CREATE FUNCTION f() RETURNS int AS $$ BEGIN RETURN 1; END $$ LANGUAGE plpgsql;
CREATE FUNCTION g() RETURNS int AS $body$ SELECT 1; $body$ LANGUAGE sql;
SELECT "col;umn" FROM t"""
    stmts = split_statements(sql)
    assert len(stmts) == 4
    assert stmts[0].endswith("DEFAULT 'a;b'")
    assert "RETURN 1; END" in stmts[1]
    assert "comentário" not in " ".join(stmts)


# --- regra própria: irreversível -----------------------------------------------

@pytest.mark.parametrize("sql", [
    "DROP TABLE iam.member;", "ALTER TABLE iam.member DROP COLUMN name;", "TRUNCATE iam.member;",
    "DROP SCHEMA iam CASCADE;",
])
def test_irreversivel_e_aviso(sql):
    assert [(f.rule, f.level) for f in lint_mod._own_rules(sql)] == [("irreversible", WARNING)]


def test_irreversivel_nao_pega_o_resto():
    assert lint_mod._own_rules("ALTER TABLE iam.member ADD x text; DROP INDEX iam.ix;") == []


# --- Squawk ----------------------------------------------------------------

@needs_squawk
@pytest.mark.parametrize("sql", [
    "ALTER TABLE iam.member ADD email VARCHAR(255) NOT NULL;",
    "ALTER TABLE iam.member ADD COLUMN email text NOT NULL;",
])
def test_not_null_sem_default_em_tabela_existente_reprova(sql):
    assert ("adding-required-field", ERROR) in rules(sql)


@needs_squawk
@pytest.mark.parametrize("sql", [
    "ALTER TABLE iam.member ADD email text NOT NULL DEFAULT 'x';",
    "ALTER TABLE iam.member ADD email text;",
    "CREATE TABLE iam.a (id bigint NOT NULL); ALTER TABLE iam.a ADD b int NOT NULL;",  # tabela nova, na mesma transação
])
def test_not_null_aceitos(sql):
    assert ("adding-required-field", ERROR) not in rules(sql)


@needs_squawk
def test_indice_fk_e_tipo_sao_avisos():
    assert rules("CREATE INDEX ix ON iam.member (name);") == [("require-concurrent-index-creation", WARNING)]
    assert rules("CREATE TABLE iam.a (id int); CREATE INDEX ix ON iam.a (id);") == []   # tabela nova
    assert rules("CREATE INDEX CONCURRENTLY ix ON iam.member (name);") == []            # fora de transação
    fk = "ALTER TABLE iam.member_login ADD CONSTRAINT fk FOREIGN KEY (member_id) REFERENCES iam.member (id)"
    assert ("constraint-missing-not-valid", WARNING) in rules(fk + ";")
    assert ("constraint-missing-not-valid", WARNING) not in rules(fk + " NOT VALID;")
    assert ("changing-column-type", WARNING) in rules("ALTER TABLE iam.member ALTER COLUMN name TYPE varchar(100);")


@needs_squawk
def test_o_que_a_regra_antiga_nao_pegava():
    assert ("adding-not-nullable-field", WARNING) in rules("ALTER TABLE iam.member ALTER COLUMN name SET NOT NULL;")
    assert ("renaming-column", WARNING) in rules("ALTER TABLE iam.member RENAME COLUMN name TO nome;")
    assert ("require-concurrent-index-deletion", WARNING) in rules("DROP INDEX iam.ix_member;")


@needs_squawk
def test_regras_desligadas_e_sql_limpo():
    # Estilo de tipo e timeouts estão desligados.
    assert lint("CREATE TABLE iam.a (id int PRIMARY KEY, nome varchar(50), em timestamp, c char(1));", "16") == []
    assert lint("ALTER TABLE iam.member ADD apelido varchar(255);", "16") == []


@needs_squawk
def test_erro_de_sintaxe_reprova():
    assert ("syntax-error", ERROR) in rules("ALTER TABLE iam.member ADD x VARCHAR(;")


@needs_squawk
def test_achado_traz_o_comando_inteiro():
    sql = "-- r1\nCREATE TABLE iam.a (id int);\n\nALTER TABLE iam.member\n  ADD email text NOT NULL;\n"
    [f] = [f for f in lint(sql, "16") if f.rule == "adding-required-field"]
    assert f.statement == "ALTER TABLE iam.member ADD email text NOT NULL"


@needs_squawk
@pytest.mark.parametrize("sql", ["ALTER TABLE iam.member DROP COLUMN name;", "DROP TABLE iam.member CASCADE;",
                                 "DROP SCHEMA iam CASCADE;"])
def test_drop_aparece_uma_vez_so_como_irreversivel(sql):
    assert rules(sql) == [("irreversible", WARNING)]


@needs_squawk
def test_catalogo_bate_com_o_squawk_da_imagem():
    """O Squawk recusa nome de regra que não conhece: ligar e desligar todas prova o catálogo inteiro."""
    for level in ("warning", "off"):
        cfg = LintConfig({k: level for k in SQUAWK_RULES})
        assert lint_mod.squawk("SELECT 1;", "16", cfg) == []


@needs_squawk
def test_nivel_configurado():
    sql = "ALTER TABLE iam.member RENAME COLUMN name TO nome; REVOKE SELECT ON iam.member FROM x;"
    found = {f.rule: f.level for f in lint(sql, "16")}
    assert found["renaming-column"] == WARNING and "ban-revoke" not in found
    found = {f.rule: f.level for f in lint(sql, "16", LintConfig({"renaming-column": "off", "ban-revoke": "error"}))}
    assert "renaming-column" not in found and found["ban-revoke"] == ERROR


def test_sem_squawk_e_erro_do_hub(monkeypatch):
    monkeypatch.setattr(lint_mod, "SQUAWK_BIN", "squawk-que-nao-existe")
    with pytest.raises(SquawkError, match="não está instalado"):
        lint("SELECT 1;")


# --- saída do update-sql ---------------------------------------------------

UPDATE_SQL = """-- *********************************************************************
-- Update Database Script
-- *********************************************************************
-- Lock Database
UPDATE public.databasechangeloglock SET LOCKED = TRUE WHERE ID = 1;

-- Changeset changelogs/whitelabel/r1_a.yaml::r1-a::dev-ana
ALTER TABLE iam.member ADD email VARCHAR(255);

INSERT INTO public.databasechangelog (ID, AUTHOR, FILENAME) VALUES ('r1-a', 'dev-ana', 'changelogs/whitelabel/r1_a.yaml');

-- Changeset changelogs/whitelabel/r2_b.sql::r2-b::dev-ana
CREATE INDEX CONCURRENTLY ix ON iam.member (email);

INSERT INTO public.databasechangelog (ID) VALUES ('r2-b');

-- Release Database Lock
UPDATE public.databasechangeloglock SET LOCKED = FALSE WHERE ID = 1;
"""


def test_extrai_so_o_changeset_pedido():
    assert changeset_sql(UPDATE_SQL, "changelogs/whitelabel/r2_b.sql", "r2-b") == \
        "CREATE INDEX CONCURRENTLY ix ON iam.member (email);"
    assert changeset_sql(UPDATE_SQL, "changelogs/whitelabel/r1_a.yaml", "r1-a") == \
        "ALTER TABLE iam.member ADD email VARCHAR(255);"
    assert changeset_sql(UPDATE_SQL, "changelogs/whitelabel/r9_x.yaml", "r9-x") == ""


# --- dump ------------------------------------------------------------------

def test_normaliza_dump():
    dump = """\\restrict abc123
-- Dumped from database version 16.16
SET statement_timeout = 0;
SELECT pg_catalog.set_config('search_path', '', false);
CREATE TABLE iam.member (
    id bigint NOT NULL,
    name text
)
WITH (pg_attver=3);


\\unrestrict abc123
"""
    out = normalize(dump)
    assert "restrict" not in out and "Dumped" not in out and "SET " not in out and "pg_attver" not in out
    assert "\n\n\n" not in out
    assert normalize(dump.replace("abc123", "zzz").replace("pg_attver=3", "pg_attver=7")) == out


def test_diff():
    d = diff("a\nb\n", "a\nc\n")
    assert "-b" in d and "+c" in d
    assert diff("x\n", "x\n") == ""


def test_ignora_opcoes_vazias_de_coluna():
    assert "SET ()" not in normalize("ALTER TABLE ONLY iam.a ALTER COLUMN b SET (pg_attver=2);\nCREATE TABLE x ();\n")


def test_canonical_ignora_ordem_das_colunas():
    a = "CREATE TABLE iam.a (\n    id bigint NOT NULL,\n    b text,\n    c int\n);"
    b = "CREATE TABLE iam.a (\n    id bigint NOT NULL,\n    c int,\n    b text\n);"
    assert canonical(a) == canonical(b)
    assert canonical(a) != canonical(a.replace("b text", "b varchar"))


def test_resumo_do_diff_do_rollback():
    d = diff("CREATE TABLE iam.a (\n    id int\n);\n", "CREATE TABLE iam.a (\n    id int\n);\nCREATE TABLE iam.extra (\n    id int\n);\nCREATE INDEX ix_extra ON iam.extra USING btree (id);\n")
    s = diff_summary(d)
    assert s.startswith("o rollback não voltou o schema ao estado anterior (") and "em iam.extra, ix_extra" in s
    assert "\n" not in s and "log do checker" in s


ROLLBACK_SQL = """-- Lock Database
UPDATE public.databasechangeloglock SET LOCKED = TRUE WHERE ID = 1 AND LOCKED = FALSE;
-- Rolling Back ChangeSet: changelogs/whitelabel/r2_b.sql::r2-b::dev
ALTER TABLE public.t1 DROP COLUMN x;
DELETE FROM public.databasechangelog WHERE ID = 'r2-b' AND AUTHOR = 'dev' AND FILENAME = 'changelogs/whitelabel/r2_b.sql';
-- Rolling Back ChangeSet: changelogs/whitelabel/r1_a.yaml::r1-a::dev
DROP TABLE public.t1;
DELETE FROM public.databasechangelog WHERE ID = 'r1-a' AND AUTHOR = 'dev' AND FILENAME = 'changelogs/whitelabel/r1_a.yaml';
-- Release Database Lock
UPDATE public.databasechangeloglock SET LOCKED = FALSE WHERE ID = 1;
"""


def test_rollback_sql_so_do_changeset_pedido():
    assert changeset_rollback_sql(ROLLBACK_SQL, "changelogs/whitelabel/r2_b.sql", "r2-b") == "ALTER TABLE public.t1 DROP COLUMN x;"
    assert changeset_rollback_sql(ROLLBACK_SQL, "changelogs/whitelabel/r1_a.yaml", "r1-a") == "DROP TABLE public.t1;"
    assert changeset_rollback_sql(ROLLBACK_SQL, "changelogs/whitelabel/r9.sql", "r9") == ""
