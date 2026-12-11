"""Drift pela API: a fila de comparações e a última comparação de cada banco. Quem compara é o deployer
(test_deployer_drift.py); aqui só a fila, as permissões e as respostas conferidas contra o contrato."""
import pytest
from psycopg.types.json import Jsonb

from tests.test_api import API, client_as
from tests.test_deployments import target
from tests.test_review import client, sql  # noqa: F401 (client é fixture)
from tests.test_users import make_user


@pytest.fixture()
def hub(client):
    sql(client, "DELETE FROM drift_checks")
    yield client
    sql(client, "DELETE FROM drift_checks")  # as correções saem junto (ON DELETE CASCADE)


def test_sem_comparacao(hub):
    dev = target(hub, "dev")
    cli = client_as(hub, 1001)
    assert cli.get(f"{API}/target-databases/{dev}/drift").json() == {"latest": None, "history": [], "fix": None, "keep_request": None}
    t = next(x for x in cli.get(f"{API}/target-databases").json()["items"] if x["id"] == dev)
    assert (t["drift_status"], t["drift_color"]) == (None, None)
    assert cli.get(f"{API}/target-databases/999999/drift").status_code == 404


def test_pedir_comparacao_pede_permissao_e_nao_duplica(hub):
    dev, prod = target(hub, "dev"), target(hub, "prod")
    assert client_as(hub, 1001).post(f"{API}/target-databases/{dev}/drift").status_code == 403   # dev sem deploy

    gid, uid = make_user(hub, "deploy-dev-drift", can_deploy_dev=True)
    cli = client_as(hub, gid)
    r = cli.post(f"{API}/target-databases/{dev}/drift")
    assert r.status_code == 202
    assert (r.json()["status"], r.json()["requested_by"]["id"]) == ("queued", uid)
    assert cli.post(f"{API}/target-databases/{dev}/drift").status_code == 409                    # já na fila
    assert cli.post(f"{API}/target-databases/{prod}/drift").status_code == 403                   # sem deploy em prod

    dba, _ = make_user(hub, "dba-drift", role="dba", can_approve=True)
    assert client_as(hub, dba).post(f"{API}/target-databases/{prod}/drift").status_code == 202


def test_ultima_comparacao_com_itens_e_cor_na_lista(hub):
    dev = target(hub, "dev")
    item = {"object_key": "iam.feng_person", "object_type": "TABLE", "kind": "changed",
            "photo_ddl": "CREATE TABLE iam.feng_person (id int, phone text);",
            "expected_ddl": "CREATE TABLE iam.feng_person (id int);",
            "revert_sql": "ALTER TABLE iam.feng_person DROP COLUMN phone;", "renamed": [], "cascade": []}
    sql(hub, """INSERT INTO drift_checks (target_database_id, status, color, expected_versions, items, script_sql,
                                          reasons, log, started_at, finished_at)
                VALUES (%s, 'done', 'ok', '{}', '[]', NULL, '[]', 'sem drift', now(), now())""", (dev,))
    sql(hub, """INSERT INTO drift_checks (target_database_id, status, color, expected_versions, items, script_sql,
                                          reasons, log, started_at, finished_at)
                VALUES (%s, 'done', 'red', '{1,2}', %s, %s, %s, 'log', now(), now())""",
        (dev, Jsonb([item]), item["revert_sql"],
         Jsonb(["a volta apaga a coluna iam.feng_person.phone, que tem dados no banco"])))
    sql(hub, "INSERT INTO drift_checks (target_database_id) VALUES (%s)", (dev,))       # outra na fila

    cli = client_as(hub, 1001)
    body = cli.get(f"{API}/target-databases/{dev}/drift").json()
    assert body["latest"]["status"] == "queued" and body["latest"]["requested_by"] is None
    assert [(h["status"], h["color"], h["item_count"]) for h in body["history"]] == [
        ("queued", None, 0), ("done", "red", 1), ("done", "ok", 0)]
    t = next(x for x in cli.get(f"{API}/target-databases").json()["items"] if x["id"] == dev)
    assert (t["drift_status"], t["drift_color"]) == ("queued", "red")


def test_tabela_nao_aceita_cor_sem_terminar(hub):
    import psycopg
    with pytest.raises(psycopg.errors.CheckViolation):
        sql(hub, "INSERT INTO drift_checks (target_database_id, status, color) VALUES (%s, 'queued', 'red')",
            (target(hub, "dev"),))


def _fix(c, target_id, script="ALTER TABLE iam.member DROP COLUMN phone;"):
    [chk] = sql(c, """INSERT INTO drift_checks (target_database_id, status, color, items, script_sql, reasons,
                                                started_at, finished_at)
                      VALUES (%s, 'done', 'yellow', '[]', %s, '[]', now(), now()) RETURNING id""", (target_id, script))
    [f] = sql(c, "INSERT INTO drift_fixes (target_database_id, drift_check_id, script_sql) VALUES (%s, %s, %s) "
                 "RETURNING id", (target_id, chk["id"], script))
    return f["id"]


def test_correcao_na_fila_do_dba_e_na_aba(hub):
    dev = target(hub, "dev")
    fid = _fix(hub, dev)
    cli = client_as(hub, 1001)
    items = cli.get(f"{API}/drift-fixes").json()["items"]
    assert [(f["id"], f["status"], f["client"], f["environment"]) for f in items] == [(fid, "awaiting_dba", "clientea", "dev")]
    assert cli.get(f"{API}/drift-fixes", params={"status": "applied"}).json()["items"] == []
    assert cli.get(f"{API}/drift-fixes", params={"status": "x"}).status_code == 400
    assert cli.get(f"{API}/target-databases/{dev}/drift").json()["fix"]["id"] == fid
    assert cli.get(f"{API}/target-databases/{dev}/drift").json()["fix"]["lint"] is None   # aberta sem lint


def test_so_dba_que_aprova_decide_e_recusar_pede_motivo(hub):
    dev = target(hub, "dev")
    fid = _fix(hub, dev)
    url = f"{API}/drift-fixes/{fid}/decision"
    assert client_as(hub, 1001).post(url, json={"decision": "approved"}).status_code == 403
    dba, uid = make_user(hub, "dba-fix", role="dba", can_approve=True)
    cli = client_as(hub, dba)
    assert cli.post(url, json={"decision": "rejected"}).status_code == 400
    r = cli.post(url, json={"decision": "approved"})
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["decided_by"]["id"]) == ("approved", uid)
    assert cli.post(url, json={"decision": "rejected", "reason": "não"}).status_code == 409
    assert cli.post(f"{API}/drift-fixes/999999/decision", json={"decision": "approved"}).status_code == 404


def test_recusar_fecha_a_correcao(hub):
    fid = _fix(hub, target(hub, "prod"))
    dba, _ = make_user(hub, "dba-fix2", role="dba", can_approve=True)
    r = client_as(hub, dba).post(f"{API}/drift-fixes/{fid}/decision", json={"decision": "rejected", "reason": "hotfix em andamento"})
    assert (r.json()["status"], r.json()["reason"]) == ("rejected", "hotfix em andamento")
    assert r.json()["finished_at"] is not None
