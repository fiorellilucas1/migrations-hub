"""GET /scopes e GET /scopes/{escopo}/schema (respostas conferidas contra o contrato)."""
from psycopg.types.json import Jsonb

from app.routes.scopes import schema_tree
from tests.test_api import API, client, login  # noqa: F401 (client é fixture)
from tests.test_review import sql

COLUMNS = {
    "iam.member.id": {"type": "bigint", "default": None, "nullable": False, "identity": True, "pk": True, "pos": 1},
    "iam.member.email": {"type": "character varying(255)", "default": None, "nullable": True, "identity": False, "pk": False, "pos": 3},
    "iam.member.name": {"type": "text", "default": "'x'::text", "nullable": False, "identity": False, "pk": False, "pos": 2},
    "event.show.id": {"type": "bigint", "default": None, "nullable": False, "identity": False, "pk": True, "pos": 1},
}
OBJECTS = {
    "indexes": [{"schema": "iam", "table": "member", "name": "pk_member", "columns": ["id"], "unique": True, "primary": True}],
    "foreign_keys": [{"schema": "event", "table": "show", "name": "fk_show_member", "columns": ["id"],
                      "references_table": "iam.member", "references_columns": ["id"]}],
    "sequences": ["iam.member_code_seq", "log.only_seq"],
}


def test_arvore_do_schema_ordena_e_agrupa():
    tree = schema_tree(COLUMNS, OBJECTS)
    assert [s["name"] for s in tree] == ["event", "iam", "log"]
    iam = tree[1]
    assert iam["sequences"] == ["member_code_seq"]
    member = iam["tables"][0]
    assert [c["name"] for c in member["columns"]] == ["id", "name", "email"]  # pela posição, não pelo nome
    assert member["columns"][0] == {"name": "id", "type": "bigint", "nullable": False, "default": None,
                                    "primary_key": True, "identity": True}
    assert member["indexes"][0]["primary"] is True
    assert tree[0]["tables"][0]["foreign_keys"][0]["references_table"] == "iam.member"
    assert tree[2] == {"name": "log", "tables": [], "sequences": ["only_seq"]}


def test_schema_do_escopo(client):
    sql(client, """INSERT INTO scope_schema (scope, main_version, baseline, columns, objects)
                   VALUES ('arvore:dev', 4, 'arvore-dev.dump', %s, %s)
                   ON CONFLICT (scope) DO UPDATE SET columns = EXCLUDED.columns, objects = EXCLUDED.objects""",
        (Jsonb(COLUMNS), Jsonb(OBJECTS)))
    cli = login(client)
    r = cli.get(f"{API}/scopes/arvore:dev/schema")
    assert r.status_code == 200
    out = r.json()
    assert (out["scope"], out["main_version"], out["baseline"]) == ("arvore:dev", 4, "arvore-dev.dump")
    assert [s["name"] for s in out["schemas"]] == ["event", "iam", "log"]

    missing = cli.get(f"{API}/scopes/naolido:dev/schema")
    assert missing.status_code == 404 and "ainda não foi lido" in missing.json()["detail"]
    assert cli.get(f"{API}/scopes/Nada/schema").status_code == 400


def test_lista_de_escopos(client):
    sql(client, "INSERT INTO target_databases (client, environment, connection_ref) VALUES ('listado', 'dev', 'X'), "
                "('listado', 'prod', 'X') ON CONFLICT DO NOTHING")
    sql(client, "INSERT INTO scope_schema (scope, main_version, baseline, columns) VALUES ('listado:dev', 1, 'b', '{}') "
                "ON CONFLICT DO NOTHING")
    try:
        items = login(client).get(f"{API}/scopes").json()["items"]
        scopes = [i["scope"] for i in items]
        assert scopes[:3] == ["whitelabel", "whitelabel:dev", "whitelabel:prod"]
        assert {"scope": "listado:dev", "schema_ready": True} in items
        assert scopes.index("listado") < scopes.index("clientea:dev")      # o cliente antes dos bancos
    finally:   # o banco listado:dev não pode sobrar: o check de whitelabel:dev rodaria nele também
        sql(client, "DELETE FROM scope_schema WHERE scope IN ('listado:dev', 'listado:prod', 'listado')")
        sql(client, "DELETE FROM target_databases WHERE client = 'listado'")
