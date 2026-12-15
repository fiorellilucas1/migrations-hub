"""Versões agrupadas pela demanda do Jira (docs/plano-versao-jira.md): aprovar, fechar, patch e ordem.
Precisa do banco do hub (rodar pelo scripts/test.sh)."""
from tests.test_worker import conn  # noqa: F401 (conn é fixture)
from tests.test_api import API, client_as, login
from tests.test_merge import FailingMerge, approve, git, provider, queued, ready_to_approve  # noqa: F401 (provider é fixture)
from app.worker import finish_release_one, publish_one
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
    a, ma = ready_to_approve(client, provider, "A", jira="DB-301")
    b, mb = ready_to_approve(client, provider, "B", jira="DB-301")
    ra = approve(dba, a)
    assert ra.status_code == 200, ra.text
    assert approve(dba, b).status_code == 200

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


def test_aprovar_depois_de_fechada_abre_um_patch(client, provider):
    dba = client_as(client, 1002)
    a, ma = ready_to_approve(client, provider, "A", jira="DB-302")
    approve(dba, a)
    assert close(dba, mig(client, ma)["release_id"]).json()["label"] == "1.1"
    for n in (1, 2):
        c, mc = ready_to_approve(client, provider, f"ajuste {n}", jira="DB-302")
        d, md = ready_to_approve(client, provider, f"ajuste {n}b", jira="DB-302")
        assert approve(dba, c).status_code == 200 and approve(dba, d).status_code == 200
        rel = mig(client, mc)["release_id"]
        assert mig(client, md)["release_id"] == rel                       # o patch junta as duas
        patch = login(client).get(f"{API}/releases/{rel}").json()
        assert (patch["status"], patch["label"], patch["parent_label"]) == ("open", None, "1.1")
        assert mig(client, mc)["version_number"] is None and f"r{c}_t.yaml" not in changelog(provider)
        assert close(dba, rel).json()["label"] == f"1.1.{n}"
        assert f"r{c}_t.yaml" in changelog(provider) and f"r{d}_t.yaml" in changelog(provider)


def test_escopo_diferente_e_outra_versao(client, provider):
    dba = client_as(client, 1002)
    a, ma = ready_to_approve(client, provider, "A", jira="DB-303")
    b, mb = ready_to_approve(client, provider, "B", jira="DB-303", scope="clientea")
    approve(dba, a), approve(dba, b)
    assert mig(client, ma)["release_id"] != mig(client, mb)["release_id"]
    scoped = login(client).get(f"{API}/releases", params={"scope": "clientea"}).json()["items"]
    assert [x["id"] for x in scoped] == [mig(client, mb)["release_id"]]


def test_fechar_com_a_main_mudada_passa_pelo_teste_da_versao(client, provider, conn):
    dba = client_as(client, 1002)
    x, mx = ready_to_approve(client, provider, "X", jira="DB-401")
    y, my = ready_to_approve(client, provider, "Y", jira="DB-402")
    approve(dba, x), approve(dba, y)                                      # X aprovada antes
    rx = mig(client, mx)["release_id"]
    assert close(dba, mig(client, my)["release_id"]).json()["label"] == "1.1"   # Y fecha antes
    r = close(dba, rx).json()
    assert (r["status"], r["label"]) == ("closing", None)                 # X nunca foi testada com Y
    assert close(dba, rx).status_code == 409
    late, _ = ready_to_approve(client, provider, "Atrasada", jira="DB-401")
    blocked = approve(dba, late)
    assert blocked.status_code == 409 and "fechando" in blocked.json()["detail"]

    assert not finish_release_one(conn, provider, rx)                     # falta o teste do runner
    sql(client, "UPDATE releases SET checked_main = 0 WHERE id = %s", (rx,))
    assert finish_release_one(conn, provider, rx)                         # testada sobre uma main antiga: testa de novo
    [row] = sql(client, "SELECT status, checked_main FROM releases WHERE id = %s", (rx,))
    assert (row["status"], row["checked_main"]) == ("closing", None)
    main = mig(client, my)["version_number"]
    sql(client, "UPDATE releases SET checked_main = %s WHERE id = %s", (main, rx))
    assert finish_release_one(conn, FailingMerge(), rx)                   # Git fora: reabre com o motivo
    r = dba.get(f"{API}/releases/{rx}").json()
    assert r["status"] == "open" and "remoto fora do ar" in r["close_error"]
    sql(client, "UPDATE releases SET status = 'closing', checked_main = %s WHERE id = %s", (main, rx))
    assert finish_release_one(conn, provider, rx)
    r = dba.get(f"{API}/releases/{rx}").json()
    assert (r["status"], r["label"], r["closed_by"], r["close_error"]) == ("closed", "1.2", "dba-bia", None)

    assert mig(client, my)["version_number"] < mig(client, mx)["version_number"]   # a ordem é a de fechamento
    text = changelog(provider)
    assert text.index(f"r{y}_t.yaml") < text.index(f"r{x}_t.yaml")


def test_requisicao_em_andamento_aparece_e_pede_confirmacao_para_fechar(client, provider):
    dba = client_as(client, 1002)
    a, ma = ready_to_approve(client, provider, "A", jira="DB-410")
    b, mb = ready_to_approve(client, provider, "B", jira="DB-410")
    listed = login(client).get(f"{API}/releases").json()
    [up] = [u for u in listed["upcoming"] if u["jira_key"] == "DB-410"]
    assert [p["request_id"] for p in up["pending"]] == [a, b] and up["scope"] == "whitelabel"

    approve(dba, a)
    rel = mig(client, ma)["release_id"]
    listed = client.get(f"{API}/releases").json()
    assert not [u for u in listed["upcoming"] if u["jira_key"] == "DB-410"]
    [o] = [r for r in listed["items"] if r["id"] == rel]
    assert [p["request_id"] for p in o["pending"]] == [b]
    r = close(dba, rel)
    assert r.status_code == 409 and f"#{b}" in r.json()["detail"]
    r = dba.post(f"{API}/releases/{rel}/close", json={"leave_pending": True})
    assert r.status_code == 200 and r.json()["status"] == "closed" and r.json()["pending"] == []
    assert queued(client, mb) == 1                                        # a main mudou: B é testada de novo


def test_sem_demanda_fecha_na_aprovacao(client, provider):
    dba = client_as(client, 1002)
    a, ma = ready_to_approve(client, provider, "A")
    r = approve(dba, a)
    assert r.status_code == 200
    rel = login(client).get(f"{API}/releases/{mig(client, ma)['release_id']}").json()
    assert rel["status"] == "closed" and rel["jira_key"] is None and rel["label"] == "1.1"
    assert r.json()["migrations"][0]["version_number"] == mig(client, ma)["version_number"] is not None


def test_mergeada_em_versao_aberta_nao_roda_check_de_novo(client, provider):
    dba = client_as(client, 1002)
    a, ma = ready_to_approve(client, provider, "A", jira="DB-304")
    approve(dba, a)
    r = dba.post(f"{API}/migrations/{ma}/check-runs")
    assert r.status_code == 409 and "já foi mergeada" in r.json()["detail"]
    assert login(client).get(f"{API}/releases/999999").status_code == 404


def test_tirar_da_versao_aberta_reprova_e_a_correcao_volta(client, provider, conn):
    dba = client_as(client, 1002)
    a, ma = ready_to_approve(client, provider, "A", jira="DB-420")
    b, mb = ready_to_approve(client, provider, "B", jira="DB-420")
    approve(dba, a), approve(dba, b)
    rel = mig(client, ma)["release_id"]
    remove = lambda cli, rid, reason="Conflita com a 1.1": cli.post(
        f"{API}/releases/{rel}/requests/{rid}/remove", json={"reason": reason})
    assert remove(login(client), a).status_code == 403
    assert remove(dba, a, " ").status_code == 400
    assert remove(dba, 999999999).status_code == 404
    r = remove(dba, a)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert r.json()["migrations"][0]["decisions"][0]["reason"] == "Conflita com a 1.1"
    assert mig(client, ma) == {"version_number": None, "merged_at": None, "release_id": None}
    assert [x["request_id"] for x in dba.get(f"{API}/releases/{rel}").json()["requests"]] == [b]

    # Corrige: commit novo na mesma branch, que já está na main do Git, e entra de novo.
    assert login(client).patch(f"{API}/requests/{a}", json={"title": "A corrigida"}).status_code == 200
    assert publish_one(conn, provider, only_request_id=a)
    sql(client, "UPDATE requests SET status = 'awaiting_dba' WHERE id = %s", (a,))   # o check, que o runner faria
    r = approve(dba, a)
    assert r.status_code == 200 and r.json()["migrations"][0]["release_id"] == rel
    sql(client, "UPDATE releases SET status = 'closing', close_requested_by = created.id FROM users created "
                "WHERE created.github_id = 1002 AND releases.id = %s", (rel,))
    assert remove(dba, b).status_code == 409                              # em teste para fechar
    sql(client, "UPDATE releases SET status = 'open' WHERE id = %s", (rel,))
    assert remove(dba, a).status_code == 200 and remove(dba, b).status_code == 200
    assert dba.get(f"{API}/releases/{rel}").status_code == 404            # vazia: deixa de existir
