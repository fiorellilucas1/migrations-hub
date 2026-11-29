"""POST /requests/preview: o arquivo que a criação geraria, sem gravar nada."""
import yaml

from tests.test_api import API, GUIDED_OK, client, login  # noqa: F401 (client é fixture)
from tests.test_review import sql


def body(**overrides):
    return {"title": "Índice em member", "mode": "guided", "scope": "core", "input": GUIDED_OK, **overrides}


def test_previa_devolve_o_arquivo_e_nao_grava(client):
    cli = login(client)
    before = sql(client, "SELECT count(*) AS n FROM requests")[0]["n"]
    ops = {"operations": [{"type": "create_index", "table": "iam.member", "columns": ["name"], "name": "ix_member_name"}]}
    r = cli.post(f"{API}/requests/preview", json=body(input=ops))
    assert r.status_code == 200
    out = r.json()
    assert out["errors"] == [] and out["file"]["file_path"] == "changelogs/core/r0_indice-em-member.yaml"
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
