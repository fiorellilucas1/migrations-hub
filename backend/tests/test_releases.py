"""Uma versão por requisição aprovada, numerada na linha do escopo: WL 43, flamengo 8.
Precisa do banco do hub (rodar pelo scripts/test.sh)."""
from tests.test_api import API, client_as, login
from tests.test_merge import approve, git, provider, ready_to_approve  # noqa: F401 (provider é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)


def mig(c, mid):
    [m] = sql(c, """SELECT m.version_number, m.merged_at, m.release_id, release_label(m.release_id) AS label
                      FROM migrations m WHERE m.id = %s""", (mid,))
    return m


def approved(c, provider, title, **kw):
    """Uma requisição aprovada. Devolve (requisição, migration já com a versão)."""
    rid, mid = ready_to_approve(c, provider, title, **kw)
    r = approve(client_as(c, 1002), rid)
    assert r.status_code == 200, r.text
    return rid, mig(c, mid)


def test_cada_escopo_tem_a_sua_linha(client, provider):
    got = [approved(client, provider, f"v{i}", scope=s)[1] for i, s in
           enumerate(("whitelabel", "clientea", "whitelabel", "clienteb", "clientea"))]
    assert [m["label"] for m in got] == ["WL 1", "clientea 1", "WL 2", "clienteb 1", "clientea 2"]
    order = [m["version_number"] for m in got]
    assert order == list(range(order[0], order[0] + 5))          # a ordem de aplicação é uma só, entre as linhas


def test_mesma_demanda_vira_uma_versao_por_requisicao(client, provider):
    a, ma = approved(client, provider, "A", jira="DB-301")
    b, mb = approved(client, provider, "B", jira="DB-301")
    assert (ma["label"], mb["label"]) == ("WL 1", "WL 2") and ma["release_id"] != mb["release_id"]
    changelog = git(provider.repo, "show", "main:changelogs/changelog.yaml")
    assert changelog.index(f"r{a}_t.yaml") < changelog.index(f"r{b}_t.yaml")
    assert git(provider.repo, "log", "-1", "--format=%s", "main") == f"WL 2: requisição {b}"


def test_listar_e_detalhar(client, provider):
    a, ma = approved(client, provider, "A")
    b, mb = approved(client, provider, "B", scope="clientea")
    items = login(client).get(f"{API}/releases").json()["items"]
    assert [(r["label"], r["request_id"], r["title"]) for r in items] == [("clientea 1", b, "B"), ("WL 1", a, "A")]
    only = client.get(f"{API}/releases", params={"scope": "clientea"}).json()["items"]
    assert [r["id"] for r in only] == [mb["release_id"]]
    one = client.get(f"{API}/releases/{ma['release_id']}").json()
    assert (one["number"], one["scope"], one["created_by"], one["version_number"]) == (1, "whitelabel", "dba-bia", ma["version_number"])
    assert client.get(f"{API}/releases/999999").status_code == 404
