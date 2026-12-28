"""Escopos com v0: POST /admin/scopes e GET /admin/scopes, GET /baselines (respostas conferidas contra o contrato)."""
import pytest

from app.git.local import LocalGitProvider
from tests.test_api import API, login
from tests.test_review import client, sql  # noqa: F401 (client é fixture)
from tests.test_users import gestor  # noqa: F401 (fixture)

BASELINE = "CREATE SCHEMA iam;\nCREATE TABLE iam.member (id bigint PRIMARY KEY);\n"


@pytest.fixture()
def provider(client, tmp_path):
    p = LocalGitProvider(tmp_path / "changelogs.git")
    client.app.state.git = p
    yield p
    # O checker (próxima etapa do test.sh) lê a v0 pelo banco do hub: nada registrado pode sobrar.
    sql(client, "DELETE FROM baselines")
    sql(client, "DELETE FROM scopes WHERE name LIKE 'bl\\_%%'")


def test_gestor_cadastra_o_escopo_com_a_v0(client, provider, gestor):  # noqa: F811
    g, _ = gestor
    sql(client, """INSERT INTO scope_schema (scope, main_version, baseline, columns) VALUES ('bl_b', 3, 'x', '{}')
                   ON CONFLICT (scope) DO UPDATE SET main_version = 3""")
    r = g.post(f"{API}/admin/scopes", json={"name": "bl_a", "sql": BASELINE})
    assert r.status_code == 201, r.text
    s = r.json()
    assert (s["name"], s["databases"], s["v0"]["file_path"], s["v0"]["scope"]) == ("bl_a", 0, "baselines/bl_a.sql", "bl_a")
    assert provider.read_file("main", "baselines/bl_a.sql") == BASELINE.strip()
    names = [x["name"] for x in g.get(f"{API}/admin/scopes").json()["items"]]
    assert names[0] == "whitelabel" and "bl_a" in names
    assert "bl_a" in [x["scope"] for x in login(client).get(f"{API}/scopes").json()["items"]]   # vira escopo da requisição
    assert login(client).get(f"{API}/baselines").json()["items"][0]["scope"] == "bl_a"
    assert sql(client, "SELECT main_version FROM scope_schema WHERE scope = 'bl_b'")[0]["main_version"] == 3
    sql(client, "DELETE FROM scope_schema WHERE scope = 'bl_b'")


def test_v0_e_fixa_e_sai_o_restrict(client, provider, gestor):  # noqa: F811
    g, _ = gestor
    r = g.post(f"{API}/admin/scopes", json={"name": "bl_r", "sql": "\\restrict AAA111\n" + BASELINE + "\\unrestrict AAA111\n"})
    assert r.status_code == 201, r.text
    assert "restrict" not in provider.read_file("main", "baselines/bl_r.sql")
    again = g.post(f"{API}/admin/scopes", json={"name": "bl_r", "sql": BASELINE})
    assert again.status_code == 409 and "já existe" in again.json()["detail"]


def test_recusas(client, provider, gestor):  # noqa: F811
    g, _ = gestor
    assert login(client).post(f"{API}/admin/scopes", json={"name": "bl_a", "sql": BASELINE}).status_code == 403  # dev
    r = g.post(f"{API}/admin/scopes", json={"name": "bl_a", "sql": "PGDMP\u0001binário"})
    assert r.status_code == 400 and "formato custom" in r.json()["detail"]
    assert g.post(f"{API}/admin/scopes", json={"name": "bl_a", "sql": "   "}).status_code == 400
    assert g.post(f"{API}/admin/scopes", json={"name": "bl_a:dev", "sql": BASELINE}).status_code == 400   # sem ambiente
    assert g.post(f"{API}/admin/scopes", json={"name": "Cliente", "sql": BASELINE}).status_code == 400
    # nada ficou: nem o escopo, nem a v0
    assert sql(client, "SELECT count(*) AS n FROM baselines")[0]["n"] == 0
    assert sql(client, "SELECT count(*) AS n FROM scopes WHERE name = 'bl_a'")[0]["n"] == 0
