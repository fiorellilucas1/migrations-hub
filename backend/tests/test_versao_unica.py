"""A versão nas telas: o rótulo da linha (WL 43, flamengo 8), o par WL.X do banco e a reversão.
Precisa do banco do hub (rodar pelo scripts/test.sh)."""
import pytest

from tests.test_api import API, client_as, login
from tests.test_deployments import applied, deploy, hub, merged_with, target  # noqa: F401 (hub é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)

ADD = {"sql": "ALTER TABLE iam.member ADD {c} int;", "rollback_sql": "ALTER TABLE iam.member DROP COLUMN {c};"}


def version(c, col, scope="whitelabel"):
    """Uma versão nova na linha do escopo, do modo SQL. Devolve (version_number, migration_id, release_id, rótulo)."""
    inp = {k: v.format(c=col) for k, v in ADD.items()}
    v, m = merged_with(c, "sql", inp, {"steps": [], "generated_sql": inp["sql"]})
    sql(c, "UPDATE migrations SET scope = %s WHERE id = %s", (scope, m))
    sql(c, "UPDATE requests SET scope = %s WHERE id = (SELECT request_id FROM migrations WHERE id = %s)", (scope, m))
    [r] = sql(c, """INSERT INTO releases (scope, number) SELECT %s, coalesce(max(number), 0) + 1 FROM releases WHERE scope = %s
                    RETURNING id, release_label(id) AS label, number""", (scope, scope))
    sql(c, "UPDATE migrations SET release_id = %s WHERE id = %s", (r["id"], m))
    return v, m, r["id"], f"{'WL' if scope == 'whitelabel' else scope} {r['number']}"


@pytest.fixture()
def clean(hub):  # noqa: F811
    yield hub
    sql(hub, "DELETE FROM decisions WHERE migration_id IN (SELECT m.id FROM migrations m JOIN requests r ON r.id = m.request_id WHERE r.reverts_release_id IS NOT NULL)")
    sql(hub, "DELETE FROM check_runs WHERE migration_id IN (SELECT m.id FROM migrations m JOIN requests r ON r.id = m.request_id WHERE r.reverts_release_id IS NOT NULL)")
    sql(hub, "DELETE FROM migrations WHERE request_id IN (SELECT id FROM requests WHERE reverts_release_id IS NOT NULL)")
    sql(hub, "DELETE FROM requests WHERE reverts_release_id IS NOT NULL")
    sql(hub, "UPDATE migrations SET release_id = NULL WHERE release_id IS NOT NULL")
    sql(hub, "DELETE FROM releases")


def bank(c, target_id):
    [t] = [x for x in login(c).get(f"{API}/target-databases").json()["items"] if x["id"] == target_id]
    return t


def test_versao_do_banco_e_o_par_das_duas_linhas(clean):
    dev = target(clean, "dev")
    assert bank(clean, dev)["current_release"] is None
    _, wl1, _, _ = version(clean, "a")
    _, c1, _, lc1 = version(clean, "b", "clientea")
    _, wl2, _, _ = version(clean, "c")
    _, c2, _, _ = version(clean, "d", "clientea")
    version(clean, "e", "clienteb")                                       # de outro cliente: não conta aqui
    assert lc1 == "clientea 1" and bank(clean, dev)["pending_count"] == 4
    for mid, pair in ((wl1, "1.0"), (c1, "1.1"), (wl2, "2.1"), (c2, "2.2")):   # o X não zera quando a WL sobe
        applied(clean, mid, dev)
        assert bank(clean, dev)["current_release"] == pair
    assert bank(clean, dev)["pending_count"] == 0


def test_pendentes_matriz_e_deploy_mostram_o_rotulo(clean):
    v1, _, _, l1 = version(clean, "a")
    v2, _, _, l2 = version(clean, "b", "clientea")
    dev, dba = target(clean, "dev"), client_as(clean, 1002)
    pending = dba.get(f"{API}/target-databases/{dev}/pending").json()["items"]
    assert [(p["version_number"], p["release_label"]) for p in pending] == [(v1, l1), (v2, l2)] == [(v1, "WL 1"), (v2, "clientea 1")]
    matrix = dba.get(f"{API}/version-matrix").json()["versions"]
    assert [x["release_label"] for x in matrix[:2]] == [l2, l1]
    r = deploy(dba, dev, v1)                                              # até a primeira: a outra fica pendente
    assert r.status_code == 202, r.text
    assert [d["release_label"] for d in r.json()["items"]] == [l1]


def test_reverter_vira_requisicao_na_mesma_linha(clean):
    _, m, rel, label = version(clean, "a", "clientea")
    sql(clean, "UPDATE requests SET jira_issue_key = 'DB-700', jira_issue_summary = 'Demanda de teste' "
               "WHERE id = (SELECT request_id FROM migrations WHERE id = %s)", (m,))
    [req] = sql(clean, "SELECT r.title FROM requests r JOIN migrations m ON m.request_id = r.id WHERE m.id = %s", (m,))
    dba = client_as(clean, 1002)
    assert login(clean).post(f"{API}/releases/{rel}/revert").status_code == 403         # só DBA
    r = dba.post(f"{API}/releases/{rel}/revert")
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["title"], body["mode"], body["scope"]) == (f"Reverte {label}: {req['title']}", "sql", "clientea")
    assert body["reverts_release"] == {"id": rel, "label": label}
    assert body["jira"] == {"key": "DB-700", "summary": "Demanda de teste"}
    assert body["input"] == {"sql": "ALTER TABLE iam.member DROP COLUMN a;", "rollback_sql": "ALTER TABLE iam.member ADD a int;"}

    dev = target(clean, "dev")
    applied(clean, m, dev)
    [a] = [x for x in dba.get(f"{API}/target-databases/{dev}/applied-migrations").json()["items"] if x["migration_id"] == m]
    assert a["release_label"] == label and a["release_revert_request_id"] == body["id"]

    again = dba.post(f"{API}/releases/{rel}/revert")
    assert again.status_code == 409 and f"#{body['id']}" in again.json()["detail"]


def move(cli, target_id, wl, own, **more):
    return cli.post(f"{API}/target-databases/{target_id}/move", json={"whitelabel": wl, "client": own, **more})


def steps(r):
    assert r.status_code == 202, r.text
    return [(d["kind"], d["release_label"]) for d in r.json()["items"]]


def done(c):
    """Como se o deployer tivesse rodado a fila."""
    for d in sql(c, "SELECT id FROM deployments WHERE status = 'queued' ORDER BY id"):
        sql(c, "UPDATE deployments SET status = 'succeeded', finished_at = now() WHERE id = %s", (d["id"],))


def test_mover_sobe_e_desce_cada_linha(clean):
    version(clean, "a")                                                   # WL 1
    version(clean, "b", "clientea")                                       # clientea 1, precisa da WL 1
    version(clean, "c", "clientea")                                       # clientea 2, precisa da WL 1
    version(clean, "d")                                                   # WL 2
    version(clean, "e", "clientea")                                       # clientea 3, precisa da WL 2
    dev, dba = target(clean, "dev"), client_as(clean, 1002)
    mins = {p["release_label"]: p["min_whitelabel"] for p in dba.get(f"{API}/target-databases/{dev}/pending").json()["items"]}
    assert mins == {"WL 1": None, "clientea 1": 1, "clientea 2": 1, "WL 2": None, "clientea 3": 2}

    r = move(dba, dev, 1, 3)
    assert r.status_code == 409 and "clientea 3 precisa da WL 2" in r.json()["detail"]
    assert move(dba, dev, 9, 0).status_code == 409                        # a linha não vai até lá
    assert move(login(clean), dev, 1, 1).status_code == 403
    assert steps(move(dba, dev, 2, 1)) == [("apply", "WL 1"), ("apply", "clientea 1"), ("apply", "WL 2")]
    assert move(dba, dev, 2, 2).status_code == 409                        # fila em andamento
    done(clean)
    assert bank(clean, dev)["current_release"] == "2.1"
    assert move(dba, dev, 2, 1).status_code == 409                        # já está nela
    assert steps(move(dba, dev, 2, 3)) == [("apply", "clientea 2"), ("apply", "clientea 3")]
    done(clean)
    # desce a WL e o cliente: na ordem inversa da que entrou neste banco (a clientea 2 entrou depois da WL 2)
    assert steps(move(dba, dev, 1, 1)) == [("rollback", "clientea 3"), ("rollback", "clientea 2"), ("rollback", "WL 2")]
    done(clean)
    # uma linha desce e a outra sobe no mesmo pedido
    assert steps(move(dba, dev, 2, 0)) == [("rollback", "clientea 1"), ("apply", "WL 2")]
    done(clean)
    assert bank(clean, dev)["current_release"] == "2.0"


def test_mover_segue_a_promocao_so_para_aplicar(clean):
    _, m, _, _ = version(clean, "a")
    prod, dba = target(clean, "prod"), client_as(clean, 1002)
    r = move(dba, prod, 1, 0)
    assert r.status_code == 409 and "Fora da ordem de promoção: WL 1" in r.json()["detail"]
    assert steps(move(dba, prod, 1, 0, override_reason="hotfix")) == [("apply", "WL 1")]
    done(clean)
    assert steps(move(dba, prod, 0, 0)) == [("rollback", "WL 1")]         # desfazer não tem trava


@pytest.fixture()
def shared_bank(clean):
    """O banco do próprio whitelabel: o cliente dele é a linha whitelabel."""
    [t] = sql(clean, """INSERT INTO target_databases (client, environment, wave, connection_ref)
                        VALUES ('whitelabel', 'dev', 1, 'test/whitelabel-dev') RETURNING id""")
    yield t["id"]
    sql(clean, "DELETE FROM deployments WHERE target_database_id = %s", (t["id"],))
    sql(clean, "DELETE FROM target_databases WHERE id = %s", (t["id"],))


def test_mover_o_banco_do_whitelabel(clean, shared_bank):
    version(clean, "a")                                                   # WL 1
    dba = client_as(clean, 1002)
    assert steps(move(dba, shared_bank, 1, 0)) == [("apply", "WL 1")]
    done(clean)
    version(clean, "b")                                                   # WL 2: sobe sem desfazer a WL 1
    assert steps(move(dba, shared_bank, 2, 0)) == [("apply", "WL 2")]
    done(clean)
    assert steps(move(dba, shared_bank, 1, 0)) == [("rollback", "WL 2")]
