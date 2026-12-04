"""Casos de geração usados pela prova com o Liquibase (scripts/check-generated-with-liquibase.sh).

Imprime um JSON com [file_path, content] de cada arquivo gerado. O banco da prova começa com
`iam.member (id bigint primary key)` e mais nada.
"""
import json

from app.generation import generate

CASES = [
    dict(request_id=1, title="Criar member_email", mode="guided", scope="whitelabel:dev", input={"operations": [
        {"type": "create_table", "table": "iam.member_email", "columns": [
            {"name": "id", "data_type": "bigint", "primary_key": True},
            {"name": "email", "data_type": "varchar(255)", "nullable": False},
            {"name": "status", "data_type": "text", "default": "'ativo'"},
            {"name": "score", "data_type": "numeric(10,2)", "default": "0"},
            {"name": "tags", "data_type": "text[]"},
            {"name": "created_at", "data_type": "timestamptz", "default": "now()"}]},
        {"type": "add_column", "table": "iam.member", "column": {"name": "nickname", "data_type": "text"}}]}),
    dict(request_id=2, title="Índice em email", mode="sql", scope="clientea:dev", input={
        "sql": "CREATE INDEX CONCURRENTLY ix_member_email_email ON iam.member_email (email);",
        "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_email_email;"}),
    dict(request_id=3, title="Duas colunas e uma função", mode="sql", scope="whitelabel:dev", input={
        "sql": ("ALTER TABLE iam.member ADD COLUMN a int;\nALTER TABLE iam.member ADD COLUMN b int;\n"
                "CREATE FUNCTION iam.f() RETURNS int LANGUAGE plpgsql AS $$ BEGIN RETURN 1; END $$;"),
        "rollback_sql": ("DROP FUNCTION iam.f();\nALTER TABLE iam.member DROP COLUMN b;\n"
                         "ALTER TABLE iam.member DROP COLUMN a;")}),
    dict(request_id=5, title="Reverte função", mode="sql", scope="whitelabel:dev", input={
        # A reversão de quem criou uma função: o CREATE FUNCTION ($$ com ";" dentro) fica no rollback.
        "sql": "CREATE FUNCTION iam.g() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\nDROP FUNCTION iam.g();",
        "rollback_sql": ("CREATE FUNCTION iam.g() RETURNS int LANGUAGE plpgsql AS $$\nDECLARE x int;\n"
                         "BEGIN x := 1; RETURN x; END\n$$;\nDROP FUNCTION iam.g();")}),
    dict(request_id=4, title="Operações com rollback automático", mode="guided", scope="whitelabel:dev", input={"operations": [
        {"type": "create_table", "table": "iam.tag", "columns": [
            {"name": "id", "data_type": "bigint", "nullable": False}, {"name": "member_id", "data_type": "bigint"},
            {"name": "code", "data_type": "text"}]},
        {"type": "add_primary_key", "table": "iam.tag", "columns": ["id"], "name": "pk_tag"},
        {"type": "create_index", "table": "iam.tag", "columns": ["member_id"], "name": "ix_tag_member_id"},
        {"type": "add_foreign_key", "table": "iam.tag", "columns": ["member_id"], "references_table": "iam.member",
         "references_columns": ["id"], "name": "fk_tag_member"},
        {"type": "add_unique", "table": "iam.tag", "columns": ["code"], "name": "uq_tag_code"},
        {"type": "set_not_null", "table": "iam.tag", "column": "code"},
        {"type": "drop_not_null", "table": "iam.tag", "column": "code"},
        {"type": "set_default", "table": "iam.tag", "column": "code", "default": "'novo'"},
        {"type": "rename_column", "table": "iam.tag", "column": "code", "new_name": "codigo"},
        {"type": "rename_table", "table": "iam.tag", "new_name": "etiqueta"},
        {"type": "create_sequence", "sequence": "iam.tag_seq", "start": 100},
        {"type": "rename_sequence", "sequence": "iam.tag_seq", "new_name": "etiqueta_seq"}]}),
]

CASES.append(
    # Default sobre default (req. 17): com o estado anterior, o changeset tem rollback explícito com o inverso.
    dict(request_id=6, title="Default sobre default", mode="guided", scope="whitelabel:dev", input={"operations": [
        {"type": "set_default", "table": "iam.member_email", "column": "status", "default": "'novo'"},
        {"type": "add_column", "table": "iam.member_email", "column": {"name": "obs", "data_type": "text"}}]},
        facts={"iam.member_email.status": {"default": "'ativo'::text", "nullable": True}}))

if __name__ == "__main__":
    files = [generate(author="dev-ana", **{"facts": {}, **c}) for c in CASES]
    print(json.dumps([[f.file_path, f.content] for f in files]))
