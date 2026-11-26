import pytest
import yaml

from app.generation import GenerationError, generate, slugify


def gen(mode, input, scope="core", title="Adicionar email em member", request_id=42):
    return generate(request_id=request_id, title=title, mode=mode, scope=scope, input=input, author="dev-ana")


def test_slugify():
    assert slugify("Adicionar e-mail em Member!") == "adicionar-e-mail-em-member"
    assert slugify("!!!") == "migration"
    assert len(slugify("x" * 30 + " " + "y" * 30)) <= 40


def test_create_table_yaml():
    f = gen("guided", {"operations": [{
        "type": "create_table", "table": "iam.member_email",
        "columns": [
            {"name": "id", "data_type": "bigint", "primary_key": True},
            {"name": "email", "data_type": "varchar(255)", "nullable": False},
            {"name": "created_at", "data_type": "timestamptz", "default": "now()"},
        ],
    }]}, title="Criar member_email")
    assert f.file_path == "changelogs/core/r42_criar-member-email.yaml"
    cs = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]
    assert cs["id"] == "r42-criar-member-email"
    assert cs["author"] == "dev-ana"
    assert cs["labels"] == "core"
    ct = cs["changes"][0]["createTable"]
    assert (ct["schemaName"], ct["tableName"]) == ("iam", "member_email")
    cols = {c["column"]["name"]: c["column"] for c in ct["columns"]}
    assert cols["id"]["constraints"] == {"primaryKey": True, "nullable": False}
    assert cols["email"]["constraints"] == {"nullable": False}
    assert cols["created_at"]["defaultValueComputed"] == "now()"
    assert "rollback" not in cs  # createTable tem rollback automático


def test_add_column_client_scope():
    f = gen("guided", {"operations": [{
        "type": "add_column", "table": "iam.member",
        "column": {"name": "email", "data_type": "varchar(255)"},
    }]}, scope="client:clientea")
    assert f.file_path == "changelogs/client-clientea/r42_adicionar-email-em-member.yaml"
    cs = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]
    assert cs["labels"] == "client-clientea"
    assert cs["changes"][0]["addColumn"]["columns"][0]["column"] == {"name": "email", "type": "varchar(255)"}


def test_guided_collects_all_errors():
    with pytest.raises(GenerationError) as e:
        gen("guided", {"operations": [
            {"type": "create_table", "table": "Member", "columns": [
                {"name": "id", "data_type": "bigint"}, {"name": "id", "data_type": "drop table x;"}]},
            {"type": "add_column", "table": "iam.member", "column": {"name": "x", "data_type": "int", "primary_key": True}},
        ]})
    msgs = " | ".join(e.value.errors)
    assert "tabela 'Member' inválida" in msgs
    assert "coluna 'id' repetida" in msgs
    assert "tipo 'drop table x;' inválido" in msgs
    assert "primary_key só é aceito em create_table" in msgs
    assert len(e.value.errors) == 4


def test_sql_formatted():
    f = gen("sql", {
        "sql": "CREATE INDEX CONCURRENTLY ix_member_email ON iam.member (email);",
        "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_email;",
    }, title="Índice em email")
    assert f.file_path == "changelogs/core/r42_indice-em-email.sql"
    lines = f.content.splitlines()
    assert lines[0] == "--liquibase formatted sql"
    assert "--changeset dev-ana:r42-indice-em-email labels:core runInTransaction:false" in lines
    assert "--rollback DROP INDEX CONCURRENTLY iam.ix_member_email;" in lines


def test_sql_do_block_disables_split():
    f = gen("sql", {"sql": "DO $$ BEGIN PERFORM 1; END $$;", "rollback_sql": "SELECT 1;"})
    assert "splitStatements:false" in f.content
    assert "runInTransaction" not in f.content


def test_sql_errors():
    with pytest.raises(GenerationError) as e:
        gen("sql", {"sql": "--changeset x:y\nSELECT 1;", "rollback_sql": "   "})
    msgs = " | ".join(e.value.errors)
    assert "rollback_sql vazio" in msgs
    assert "diretiva do Liquibase" in msgs


def test_invalid_scope():
    with pytest.raises(GenerationError):
        gen("sql", {"sql": "SELECT 1;", "rollback_sql": "SELECT 1;"}, scope="foo")
