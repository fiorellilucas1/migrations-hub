"""Uma numeração só: as telas mostram a versão da demanda (1.2, 1.2.1); o deploy, o rollback e a reversão andam
pela versão inteira. Precisa do banco do hub (rodar pelo scripts/test.sh)."""
import pytest

from tests.test_api import API, client_as, login
from tests.test_deployments import applied, deploy, hub, merged_with, rollback, target  # noqa: F401 (hub é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)

ADD = {"sql": "ALTER TABLE iam.member ADD {c} int;", "rollback_sql": "ALTER TABLE iam.member DROP COLUMN {c};"}


def release(c, jira="DB-700"):
    """Versão fechada 1.N (N livre). Devolve (id, rótulo)."""
    [r] = sql(c, """INSERT INTO releases (scope, jira_key, jira_summary, status, major, minor, closed_at)
                    SELECT 'whitelabel', %s, 'Demanda de teste', 'closed', 1, coalesce(max(minor), 0) + 1, now()
                    FROM releases RETURNING id, minor""", (jira,))
    return r["id"], f"1.{r['minor']}"


def in_release(c, release_id, col):
    """Requisição do modo SQL, mergeada na versão dada. Devolve (version_number, migration_id)."""
    inp = {k: v.format(c=col) for k, v in ADD.items()}
    v, m = merged_with(c, "sql", inp, {"steps": [], "generated_sql": inp["sql"]})
    sql(c, "UPDATE migrations SET release_id = %s WHERE id = %s", (release_id, m))
    return v, m


@pytest.fixture()
def clean(hub):  # noqa: F811
    yield hub
    sql(hub, "DELETE FROM decisions WHERE migration_id IN (SELECT m.id FROM migrations m JOIN requests r ON r.id = m.request_id WHERE r.reverts_release_id IS NOT NULL)")
    sql(hub, "DELETE FROM check_runs WHERE migration_id IN (SELECT m.id FROM migrations m JOIN requests r ON r.id = m.request_id WHERE r.reverts_release_id IS NOT NULL)")
    sql(hub, "DELETE FROM migrations WHERE request_id IN (SELECT id FROM requests WHERE reverts_release_id IS NOT NULL)")
    sql(hub, "DELETE FROM requests WHERE reverts_release_id IS NOT NULL")
    sql(hub, "UPDATE migrations SET release_id = NULL WHERE release_id IS NOT NULL")
    sql(hub, "DELETE FROM releases")


def test_deploy_aplica_a_versao_inteira(clean):
    rel, label = release(clean)
    v1, _ = in_release(clean, rel, "a")
    v2, _ = in_release(clean, rel, "b")
    dev, dba = target(clean, "dev"), client_as(clean, 1002)

    pending = dba.get(f"{API}/target-databases/{dev}/pending").json()["items"]
    assert [(p["version_number"], p["release_label"], p["jira_key"]) for p in pending] == [(v1, label, "DB-700"), (v2, label, "DB-700")]
    r = deploy(dba, dev, v1)                                            # para no meio da versão
    assert r.status_code == 409 and f"A versão {label} tem mais requisições" in r.json()["detail"]
    r = deploy(dba, dev, v2)
    assert r.status_code == 202, r.text
    assert {d["release_label"] for d in r.json()["items"]} == {label}


def test_banco_mostra_a_versao_atual_e_pendentes_por_versao(clean):
    rel, label = release(clean)
    v1, m1 = in_release(clean, rel, "a")
    in_release(clean, rel, "b")
    rel2, label2 = release(clean, "DB-701")
    in_release(clean, rel2, "c")
    dev = target(clean, "dev")
    for m in (m1,):
        applied(clean, m, dev)
    [t] = [x for x in login(clean).get(f"{API}/target-databases").json()["items"] if x["id"] == dev]
    assert t["current_release"] == label and t["pending_count"] == 2      # o resto da 1.N e a 1.N+1: duas versões
    matrix = clean.get(f"{API}/version-matrix").json()["versions"]
    assert [x["release_label"] for x in matrix[:3]] == [label2, label, label]


def test_rollback_nao_parte_a_versao(clean):
    rel, label = release(clean)
    v1, m1 = in_release(clean, rel, "a")
    v2, m2 = in_release(clean, rel, "b")
    dev, dba = target(clean, "dev"), client_as(clean, 1002)
    applied(clean, m1, dev), applied(clean, m2, dev)
    r = rollback(dba, dev, v1)
    assert r.status_code == 409 and f"A versão {label} ficaria pela metade" in r.json()["detail"]
    r = rollback(dba, dev, v1 - 1)
    assert r.status_code == 202 and [d["version_number"] for d in r.json()["items"]] == [v2, v1]


def test_titulo_da_reversao_nao_lista_a_versao_inteira(clean):
    rel, label = release(clean)
    for c in "abcdefg":
        in_release(clean, rel, c)
    r = client_as(clean, 1002).post(f"{API}/releases/{rel}/revert")
    assert r.status_code == 201, r.text
    assert r.json()["title"].count("#") == 5 and r.json()["title"].endswith(" e mais 2")
    assert r.json()["input"]["sql"].count("-- desfaz #") == 7


def test_reverter_a_versao_inteira(clean):
    rel, label = release(clean)
    _, m1 = in_release(clean, rel, "a")
    _, m2 = in_release(clean, rel, "b")
    [r1, r2] = [sql(clean, "SELECT request_id FROM migrations WHERE id = %s", (m,))[0]["request_id"] for m in (m1, m2)]
    dba = client_as(clean, 1002)

    assert login(clean).post(f"{API}/releases/{rel}/revert").status_code == 403         # só DBA
    r = dba.post(f"{API}/releases/{rel}/revert")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["title"] == f"Reverte {label} (DB-700): #{r1}, #{r2}" and body["mode"] == "sql"
    assert body["reverts_release"] == {"id": rel, "label": label}
    assert body["jira"] == {"key": "DB-700", "summary": "Demanda de teste"}          # no merge, vira patch da versão
    undo, redo = body["input"]["sql"], body["input"]["rollback_sql"]
    assert undo.index("DROP COLUMN b") < undo.index("DROP COLUMN a")                    # da última para a primeira
    assert redo.index("ADD a int") < redo.index("ADD b int")

    dev = target(clean, "dev")
    applied(clean, m1, dev)
    [a] = [x for x in dba.get(f"{API}/target-databases/{dev}/applied-migrations").json()["items"] if x["migration_id"] == m1]
    assert a["release_label"] == label and a["release_revert_request_id"] == body["id"]

    again = dba.post(f"{API}/releases/{rel}/revert")
    assert again.status_code == 409 and f"#{body['id']}" in again.json()["detail"]


def test_reverter_versao_aberta_e_409(clean):
    [r] = sql(clean, "INSERT INTO releases (scope, jira_key, jira_summary) VALUES ('whitelabel', 'DB-702', 'x') RETURNING id")
    r = client_as(clean, 1002).post(f"{API}/releases/{r['id']}/revert")
    assert r.status_code == 409 and "fechada" in r.json()["detail"]
