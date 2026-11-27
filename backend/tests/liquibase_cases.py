"""Casos de geração usados pela prova com o Liquibase (scripts/check-generated-with-liquibase.sh).

Imprime um JSON com [file_path, content] de cada arquivo gerado. O banco da prova começa com
`iam.member (id bigint primary key)` e mais nada.
"""
import json

from app.generation import generate

CASES = [
    dict(request_id=1, title="Criar member_email", mode="guided", scope="core", input={"operations": [
        {"type": "create_table", "table": "iam.member_email", "columns": [
            {"name": "id", "data_type": "bigint", "primary_key": True},
            {"name": "email", "data_type": "varchar(255)", "nullable": False},
            {"name": "status", "data_type": "text", "default": "'ativo'"},
            {"name": "score", "data_type": "numeric(10,2)", "default": "0"},
            {"name": "tags", "data_type": "text[]"},
            {"name": "created_at", "data_type": "timestamptz", "default": "now()"}]},
        {"type": "add_column", "table": "iam.member", "column": {"name": "nickname", "data_type": "text"}}]}),
    dict(request_id=2, title="Índice em email", mode="sql", scope="client:clientea", input={
        "sql": "CREATE INDEX CONCURRENTLY ix_member_email_email ON iam.member_email (email);",
        "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_email_email;"}),
    dict(request_id=3, title="Duas colunas e uma função", mode="sql", scope="core", input={
        "sql": ("ALTER TABLE iam.member ADD COLUMN a int;\nALTER TABLE iam.member ADD COLUMN b int;\n"
                "CREATE FUNCTION iam.f() RETURNS int LANGUAGE plpgsql AS $$ BEGIN RETURN 1; END $$;"),
        "rollback_sql": ("DROP FUNCTION iam.f();\nALTER TABLE iam.member DROP COLUMN b;\n"
                         "ALTER TABLE iam.member DROP COLUMN a;")}),
]

if __name__ == "__main__":
    files = [generate(author="dev-ana", **c) for c in CASES]
    print(json.dumps([[f.file_path, f.content] for f in files]))
