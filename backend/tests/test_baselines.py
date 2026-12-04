"""POST /baselines/{escopo} e GET /baselines (respostas conferidas contra o contrato)."""
import pytest

from app.git.local import LocalGitProvider
from tests.test_api import API, client_as, login
from tests.test_review import client, sql  # noqa: F401 (client é fixture)

BASELINE = "CREATE SCHEMA iam;\nCREATE TABLE iam.member (id bigint PRIMARY KEY);\n"


@pytest.fixture()
def provider(client, tmp_path):
    p = LocalGitProvider(tmp_path / "changelogs.git")
    client.app.state.git = p
    yield p
    # O runner (próxima etapa do test.sh) lê a baseline pelo banco do hub: nada registrado pode sobrar.
    sql(client, "DELETE FROM baselines")


def test_dba_registra_a_baseline_na_main(client, provider):
    sql(client, """INSERT INTO scope_schema (scope, main_version, baseline, columns) VALUES
                   ('bl_a:dev', 3, 'x', '{}'), ('bl_b:dev', 3, 'x', '{}'), ('whitelabel:dev', 3, 'x', '{}'),
                   ('bl_a:prod', 3, 'x', '{}'), ('whitelabel:prod', 3, 'x', '{}')
                   ON CONFLICT (scope) DO UPDATE SET main_version = 3""")
    dba = client_as(client, 1002)
    r = dba.post(f"{API}/baselines/bl_a:dev", json={"sql": BASELINE})
    assert r.status_code == 201, r.text
    b = r.json()
    assert (b["scope"], b["file_path"], b["created_by"]) == ("bl_a:dev", "baselines/bl_a-dev.sql", "dba-bia")
    assert provider.read_file("main", "baselines/bl_a-dev.sql") == BASELINE.strip()
    # o schema do banco e o do compartilhado do ambiente (o comum aos bancos) ficam desatualizados; os outros não
    rows = {r["scope"]: r["main_version"] for r in sql(client, "SELECT scope, main_version FROM scope_schema WHERE "
                                                               "scope IN ('bl_a:dev', 'bl_b:dev', 'whitelabel:dev', "
                                                               "'bl_a:prod', 'whitelabel:prod')")}
    assert rows == {"bl_a:dev": -1, "whitelabel:dev": -1, "bl_b:dev": 3, "bl_a:prod": 3, "whitelabel:prod": 3}
    items = login(client).get(f"{API}/baselines").json()["items"]
    assert items[0]["scope"] == "bl_a:dev"
    sql(client, "DELETE FROM scope_schema WHERE scope IN ('bl_a:dev', 'bl_b:dev', 'whitelabel:dev', 'bl_a:prod', "
                "'whitelabel:prod')")


def test_recusas(client, provider):
    assert login(client).post(f"{API}/baselines/bl_a:dev", json={"sql": BASELINE}).status_code == 403  # dev
    dba = client_as(client, 1002)
    r = dba.post(f"{API}/baselines/bl_a:dev", json={"sql": "PGDMP\u0001binário"})
    assert r.status_code == 400 and "formato custom" in r.json()["detail"]
    assert dba.post(f"{API}/baselines/bl_a:dev", json={"sql": "   "}).status_code == 400
    r = dba.post(f"{API}/baselines/whitelabel:dev", json={"sql": BASELINE})
    assert r.status_code == 400 and "não tem baseline própria" in r.json()["detail"]
    assert dba.post(f"{API}/baselines/Cliente", json={"sql": BASELINE}).status_code == 400
    assert dba.post(f"{API}/baselines/bl_a:qa", json={"sql": BASELINE}).status_code == 400
    assert sql(client, "SELECT count(*) AS n FROM baselines")[0]["n"] == 0


def test_mesmo_dump_com_chave_do_restrict_diferente_e_a_mesma_baseline(client, provider):
    """O pg_dump/pg_restore recentes põem \\restrict <chave aleatória> em cada execução: sai no registro, e o mesmo
    dump dá o mesmo commit e o mesmo sha256."""
    dba = client_as(client, 1002)
    a = dba.post(f"{API}/baselines/bl_r:dev", json={"sql": "\\restrict AAA111\n" + BASELINE + "\\unrestrict AAA111\n"}).json()
    b = dba.post(f"{API}/baselines/bl_r:dev", json={"sql": "\\restrict BBB222\n" + BASELINE + "\\unrestrict BBB222\n"}).json()
    assert (a["commit_sha"], a["sha256"]) == (b["commit_sha"], b["sha256"])
    assert "restrict" not in provider.read_file("main", "baselines/bl_r-dev.sql")
