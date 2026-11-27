"""Partes puras do runner: lint, divisão de comandos, extração do SQL do changeset e normalização do dump."""
import pytest

from app.runner.liquibase import changeset_sql
from app.runner.lint import ERROR, WARNING, lint, split_statements
from app.runner.schema import canonical, diff, normalize


def rules(sql):
    return [(f.rule, f.level) for f in lint(sql)]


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


# --- regras ----------------------------------------------------------------

@pytest.mark.parametrize("sql", [
    "ALTER TABLE iam.member ADD email VARCHAR(255) NOT NULL;",
    "ALTER TABLE iam.member ADD COLUMN email text NOT NULL;",
    'ALTER TABLE "iam"."member" ADD COLUMN x int NOT NULL;',
])
def test_not_null_sem_default_e_erro(sql):
    assert rules(sql) == [("not_null_without_default", ERROR)]


@pytest.mark.parametrize("sql", [
    "ALTER TABLE iam.member ADD email text NOT NULL DEFAULT 'x';",
    "ALTER TABLE iam.member ADD email text;",
    "CREATE TABLE iam.a (id bigint NOT NULL); ALTER TABLE iam.a ADD b int NOT NULL;",  # tabela nova, vazia
    "ALTER TABLE iam.member ADD CONSTRAINT ck CHECK (name IS NOT NULL);",
])
def test_not_null_aceitos(sql):
    assert ("not_null_without_default", ERROR) not in rules(sql)


@pytest.mark.parametrize("sql", [
    "DROP TABLE iam.member;", "ALTER TABLE iam.member DROP COLUMN name;", "TRUNCATE iam.member;",
    "DROP SCHEMA iam CASCADE;",
])
def test_irreversivel_e_aviso(sql):
    assert ("irreversible", WARNING) in rules(sql)


def test_indice_sem_concurrently():
    assert rules("CREATE INDEX ix ON iam.member (name);") == [("index_without_concurrently", WARNING)]
    assert rules("CREATE UNIQUE INDEX CONCURRENTLY ix ON iam.member (name);") == []
    assert rules("CREATE TABLE iam.a (id int); CREATE INDEX ix ON iam.a (id);") == []  # tabela nova


def test_alter_type_e_fk():
    assert rules("ALTER TABLE iam.member ALTER COLUMN name TYPE varchar(100);") == [("alter_column_type", WARNING)]
    assert rules("ALTER TABLE iam.member ALTER name SET DATA TYPE text;") == [("alter_column_type", WARNING)]
    fk = "ALTER TABLE iam.member_login ADD CONSTRAINT fk FOREIGN KEY (member_id) REFERENCES iam.member (id)"
    assert rules(fk + ";") == [("foreign_key_without_not_valid", WARNING)]
    assert rules(fk + " NOT VALID;") == []


def test_sql_limpo_nao_gera_nada():
    assert lint("CREATE TABLE iam.a (id bigint PRIMARY KEY, name text NOT NULL);") == []


# --- saída do update-sql ---------------------------------------------------

UPDATE_SQL = """-- *********************************************************************
-- Update Database Script
-- *********************************************************************
-- Lock Database
UPDATE public.databasechangeloglock SET LOCKED = TRUE WHERE ID = 1;

-- Changeset changelogs/core/r1_a.yaml::r1-a::dev-ana
ALTER TABLE iam.member ADD email VARCHAR(255);

INSERT INTO public.databasechangelog (ID, AUTHOR, FILENAME) VALUES ('r1-a', 'dev-ana', 'changelogs/core/r1_a.yaml');

-- Changeset changelogs/core/r2_b.sql::r2-b::dev-ana
CREATE INDEX CONCURRENTLY ix ON iam.member (email);

INSERT INTO public.databasechangelog (ID) VALUES ('r2-b');

-- Release Database Lock
UPDATE public.databasechangeloglock SET LOCKED = FALSE WHERE ID = 1;
"""


def test_extrai_so_o_changeset_pedido():
    assert changeset_sql(UPDATE_SQL, "changelogs/core/r2_b.sql", "r2-b") == \
        "CREATE INDEX CONCURRENTLY ix ON iam.member (email);"
    assert changeset_sql(UPDATE_SQL, "changelogs/core/r1_a.yaml", "r1-a") == \
        "ALTER TABLE iam.member ADD email VARCHAR(255);"
    assert changeset_sql(UPDATE_SQL, "changelogs/core/r9_x.yaml", "r9-x") == ""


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
