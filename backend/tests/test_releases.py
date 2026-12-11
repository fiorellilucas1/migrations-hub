"""Versões agrupadas pela demanda do Jira (docs/plano-versao-jira.md): merge na versão aberta, fechar, patch e ordem.
Precisa do banco do hub (rodar pelo scripts/test.sh)."""
from tests.test_api import API, client_as, login
from tests.test_merge import approved, git, merge, provider  # noqa: F401 (provider é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)


def mig(c, mid):
    [m] = sql(c, "SELECT version_number, merged_at, release_id FROM migrations WHERE id = %s", (mid,))
    return m


def changelog(provider):
    return git(provider.repo, "show", "main:changelogs/changelog.yaml")


def close(cli, release_id):
    return cli.post(f"{API}/releases/{release_id}/close")


def test_mesma_demanda_acumula_na_versao_aberta_e_fecha_com_numero(client, provider):
    dba = client_as(client, 1002)
    a, ma = approved(client, provider, "A", jira="DB-301")
    b, mb = approved(client, provider, "B", jira="DB-301")
    ra = merge(dba, a)
    assert ra.status_code == 200, ra.text
    assert merge(dba, b).status_code == 200

    # mergeadas, na mesma versão, sem número e fora do changelog
    rel = mig(client, ma)["release_id"]
    assert rel is not None and mig(client, mb)["release_id"] == rel
    assert mig(client, ma)["version_number"] is None and mig(client, ma)["merged_at"] is not None
    assert f"r{a}_t.yaml" not in changelog(provider) and f"r{b}_t.yaml" not in changelog(provider)
    assert git(provider.repo, "log", "-1", "--format=%s", "main") == f"merge: requisição {b} na versão aberta DB-301 (whitelabel)"
    opened = login(client).get(f"{API}/releases", params={"status": "open"}).json()["items"]
    [o] = [x for x in opened if x["id"] == rel]
    assert o["jira_key"] == "DB-301" and o["status"] == "open" and o["label"] is None
    assert [r["request_id"] for r in o["requests"]] == [a, b]
    assert all(v["request_id"] not in (a, b) for v in client.get(f"{API}/versions").json()["items"])

    assert close(login(client), rel).status_code == 403                  # dev não fecha
    r = close(dba, rel)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "closed" and body["label"] == "1.1" and body["closed_by"] == "dba-bia"
    va, vb = mig(client, ma)["version_number"], mig(client, mb)["version_number"]
    assert vb == va + 1                                                   # na ordem do merge
    text = changelog(provider)
    assert text.index(f"r{a}_t.yaml") < text.index(f"r{b}_t.yaml")
    assert git(provider.repo, "log", "-1", "--format=%s", "main") == "versão 1.1: DB-301 (whitelabel)"
    assert close(dba, rel).status_code == 409                             # já fechada


def test_merge_depois_de_fechada_vira_patch(client, provider):
    dba = client_as(client, 1002)
    a, ma = approved(client, provider, "A", jira="DB-302")
    merge(dba, a)
    assert close(dba, mig(client, ma)["release_id"]).json()["label"] == "1.1"
    for n in (1, 2):
        c, mc = approved(client, provider, f"ajuste {n}", jira="DB-302")
        assert merge(dba, c).status_code == 200
        patch = login(client).get(f"{API}/releases/{mig(client, mc)['release_id']}").json()
        assert patch["label"] == f"1.1.{n}" and patch["status"] == "closed"
        assert mig(client, mc)["version_number"] is not None and f"r{c}_t.yaml" in changelog(provider)


def test_escopo_diferente_e_outra_versao(client, provider):
    dba = client_as(client, 1002)
    a, ma = approved(client, provider, "A", jira="DB-303")
    b, mb = approved(client, provider, "B", jira="DB-303", scope="clientea")
    merge(dba, a), merge(dba, b)
    assert mig(client, ma)["release_id"] != mig(client, mb)["release_id"]
    scoped = login(client).get(f"{API}/releases", params={"scope": "clientea"}).json()["items"]
    assert [x["id"] for x in scoped] == [mig(client, mb)["release_id"]]


def test_a_ordem_e_a_de_fechamento(client, provider):
    dba = client_as(client, 1002)
    x, mx = approved(client, provider, "X", jira="DB-401")
    y, my = approved(client, provider, "Y", jira="DB-402")
    merge(dba, x), merge(dba, y)                                          # X mergeada antes
    assert close(dba, mig(client, my)["release_id"]).json()["label"] == "1.1"   # Y fecha antes
    assert close(dba, mig(client, mx)["release_id"]).json()["label"] == "1.2"
    assert mig(client, my)["version_number"] < mig(client, mx)["version_number"]
    text = changelog(provider)
    assert text.index(f"r{y}_t.yaml") < text.index(f"r{x}_t.yaml")


def test_sem_demanda_fecha_no_merge(client, provider):
    dba = client_as(client, 1002)
    a, ma = approved(client, provider, "A")
    r = merge(dba, a)
    assert r.status_code == 200
    rel = login(client).get(f"{API}/releases/{mig(client, ma)['release_id']}").json()
    assert rel["status"] == "closed" and rel["jira_key"] is None and rel["label"] == "1.1"
    assert r.json()["migrations"][0]["version_number"] == mig(client, ma)["version_number"] is not None


def test_mergeada_em_versao_aberta_nao_roda_check_de_novo(client, provider):
    dba = client_as(client, 1002)
    a, ma = approved(client, provider, "A", jira="DB-304")
    merge(dba, a)
    r = dba.post(f"{API}/migrations/{ma}/check-runs")
    assert r.status_code == 409 and "já foi mergeada" in r.json()["detail"]
    assert login(client).get(f"{API}/releases/999999").status_code == 404
