"""POST /requests/preview: o arquivo que a criação geraria, sem gravar nada."""
import yaml
from psycopg.types.json import Jsonb

from tests.test_api import API, GUIDED_OK, client, login  # noqa: F401 (client é fixture)
from tests.test_review import sql


def body(**overrides):
    return {"title": "Índice em member", "mode": "guided", "scope": "whitelabel", "input": GUIDED_OK, **overrides}


def test_previa_devolve_o_arquivo_e_nao_grava(client):
    cli = login(client)
    before = sql(client, "SELECT count(*) AS n FROM requests")[0]["n"]
    ops = {"operations": [{"type": "create_index", "table": "iam.member", "columns": ["name"], "name": "ix_member_name"}]}
    r = cli.post(f"{API}/requests/preview", json=body(input=ops))
    assert r.status_code == 200
    out = r.json()
    assert out["errors"] == [] and out["file"]["file_path"] == "changelogs/whitelabel/r0_indice-em-member.yaml"
    cs = yaml.safe_load(out["file"]["content"])["databaseChangeLog"][0]["changeSet"]
    assert cs["author"] == "dev-ana" and cs["changes"][0]["createIndex"]["indexName"] == "ix_member_name"
    assert sql(client, "SELECT count(*) AS n FROM requests")[0]["n"] == before


def test_previa_com_erro_de_geracao_lista_os_erros(client):
    ops = {"operations": [{"type": "rename_column", "table": "Member", "column": "name", "new_name": "nome completo"}]}
    out = login(client).post(f"{API}/requests/preview", json=body(input=ops)).json()
    assert out["file"] is None
    assert any("tabela 'Member' inválida" in e for e in out["errors"])
    assert any("novo nome 'nome completo' inválido" in e for e in out["errors"])


def test_previa_modo_sql(client):
    out = login(client).post(f"{API}/requests/preview", json=body(mode="sql", input={
        "sql": "CREATE TABLE iam.x (id int);", "rollback_sql": "DROP TABLE iam.x;"})).json()
    assert out["file"]["file_path"].endswith(".yaml")
    cs = yaml.safe_load(out["file"]["content"])["databaseChangeLog"][0]["changeSet"]
    assert cs["rollback"] == [{"sql": {"sql": "DROP TABLE iam.x;"}}]


def test_previa_exige_login_e_corpo_valido(client):
    client.cookies.clear()
    assert client.post(f"{API}/requests/preview", json=body()).status_code == 401
    r = login(client).post(f"{API}/requests/preview", json=body(input={"operations": [{"type": "x"}]}))
    assert r.status_code == 400


# --- estado das colunas do escopo (scope_schema) --------------------------------------

SET_DEFAULT = {"operations": [{"type": "set_default", "table": "iam.member", "column": "created_at",
                               "default": "'2020-01-01'"}]}


def with_state(client, scope, columns, version=3):
    sql(client, """INSERT INTO scope_schema (scope, main_version, baseline, columns) VALUES (%s, %s, 'whitelabel.dump', %s)
                   ON CONFLICT (scope) DO UPDATE SET main_version = EXCLUDED.main_version, columns = EXCLUDED.columns""",
        (scope, version, Jsonb(columns)))


def test_previa_usa_o_default_anterior_no_rollback(client):
    with_state(client, "client:fatos", {"iam.member.created_at": {"default": "now()", "nullable": False}})
    out = login(client).post(f"{API}/requests/preview", json=body(scope="client:fatos", input=SET_DEFAULT)).json()
    cs = yaml.safe_load(out["file"]["content"])["databaseChangeLog"][0]["changeSet"]
    assert cs["rollback"][0]["addDefaultValue"]["defaultValueComputed"] == "now()"


def test_sem_estado_do_escopo_a_previa_e_a_criacao_recusam(client):
    cli = login(client)
    out = cli.post(f"{API}/requests/preview", json=body(scope="client:semestado", input=SET_DEFAULT)).json()
    assert out["file"] is None and "estado do schema" in out["errors"][0]
    r = cli.post(f"{API}/requests", json=body(scope="client:semestado", input=SET_DEFAULT)).json()
    assert r["status"] == "generation_failed" and "estado do schema" in r["generation_error"]


def test_criacao_guarda_o_estado_e_o_detalhe_usa_o_guardado(client):
    with_state(client, "client:guarda", {"iam.member.created_at": {"default": "now()", "nullable": False}}, version=7)
    cli = login(client)
    r = cli.post(f"{API}/requests", json=body(scope="client:guarda", input=SET_DEFAULT)).json()
    [row] = sql(client, "SELECT schema_facts, schema_version FROM requests WHERE id = %s", (r["id"],))
    assert row["schema_version"] == 7
    assert row["schema_facts"] == {"iam.member.created_at": {"default": "now()", "nullable": False}}
    # O estado do escopo muda depois; o arquivo da requisição continua o da criação.
    with_state(client, "client:guarda", {"iam.member.created_at": {"default": None, "nullable": False}}, version=8)
    detail = cli.get(f"{API}/requests/{r['id']}").json()
    cs = yaml.safe_load(detail["generated_file"]["content"])["databaseChangeLog"][0]["changeSet"]
    assert cs["rollback"][0]["addDefaultValue"]["defaultValueComputed"] == "now()"


def test_requisicao_sem_operacao_que_precisa_nao_guarda_estado(client):
    r = login(client).post(f"{API}/requests", json=body(scope="client:semestado")).json()
    assert r["status"] == "awaiting_publish"
    [row] = sql(client, "SELECT schema_facts, schema_version FROM requests WHERE id = %s", (r["id"],))
    assert row == {"schema_facts": None, "schema_version": None}
