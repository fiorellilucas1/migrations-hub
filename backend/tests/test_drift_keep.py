"""Drift: "Manter no banco". O que mudou fora do hub vira uma requisição normal, com o SQL que leva o esperado até o
banco. Quem aplica no banco do drift (changelog-sync) é o deployer (test_deployer_integration.py)."""
import pytest
from psycopg.types.json import Jsonb

from tests.test_api import API, client_as, login
from tests.test_deployments import target
from tests.test_review import client, sql  # noqa: F401 (client é fixture)

ITEM = {"object_key": "iam.member", "object_type": "TABLE", "kind": "changed",
        "photo_ddl": "CREATE TABLE iam.member (id int, phone text);", "expected_ddl": "CREATE TABLE iam.member (id int);",
        "accept_sql": "ALTER TABLE iam.member ADD COLUMN phone text;",
        "revert_sql": "ALTER TABLE iam.member DROP COLUMN phone;", "renamed": [], "cascade": []}


def _clean(c):
    keeps = "SELECT id FROM requests WHERE keeps_drift_target_id IS NOT NULL"
    for t in ("decisions", "check_runs"):
        sql(c, f"DELETE FROM {t} WHERE migration_id IN (SELECT id FROM migrations WHERE request_id IN ({keeps}))")
    sql(c, f"DELETE FROM migrations WHERE request_id IN ({keeps})")
    sql(c, "DELETE FROM requests WHERE keeps_drift_target_id IS NOT NULL")
    sql(c, "DELETE FROM drift_checks")


@pytest.fixture()
def hub(client):
    _clean(client)
    yield client
    _clean(client)


def drifted(c, target_id, items=(ITEM,), color="yellow"):
    """Última comparação com drift e a correção esperando o DBA. Devolve o id da correção."""
    [chk] = sql(c, """INSERT INTO drift_checks (target_database_id, status, color, items, script_sql, reasons,
                                                started_at, finished_at)
                      VALUES (%s, 'done', %s, %s, 'x', '[]', now(), now()) RETURNING id""",
                (target_id, color, Jsonb(list(items))))
    [f] = sql(c, "INSERT INTO drift_fixes (target_database_id, drift_check_id, script_sql) VALUES (%s, %s, 'x') "
                 "RETURNING id", (target_id, chk["id"]))
    return f["id"]


def keep(cli, target_id, **body):
    return cli.post(f"{API}/target-databases/{target_id}/drift/keep", json=body)


def test_manter_cria_a_requisicao_e_recusa_a_correcao(hub):
    dev = target(hub, "dev")
    fix = drifted(hub, dev)
    dba = client_as(hub, 1002)

    assert keep(login(hub), dev).status_code == 403                       # dev não decide
    r = keep(dba, dev)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["mode"] == "sql" and body["scope"] == "clientea" and body["jira"] is None
    assert body["title"] == "Mantém o drift de clientea/dev: iam.member"
    assert body["input"] == {"sql": "-- changed: table iam.member\nALTER TABLE iam.member ADD COLUMN phone text;",
                             "rollback_sql": "-- changed: table iam.member\nALTER TABLE iam.member DROP COLUMN phone;"}
    assert body["keeps_drift"]["target_database_id"] == dev and body["keeps_drift"]["target"] == "clientea/dev"

    [f] = sql(hub, "SELECT status, reason FROM drift_fixes WHERE id = %s", (fix,))
    assert f["status"] == "rejected" and f["reason"] == f"Mantido no banco: requisição #{body['id']}."
    drift = dba.get(f"{API}/target-databases/{dev}/drift").json()
    assert drift["keep_request"]["id"] == body["id"]

    again = keep(dba, dev)                                                 # uma de cada vez
    assert again.status_code == 409 and f"#{body['id']}" in again.json()["detail"]


def test_correcao_reaberta_nao_desfaz_o_drift_mantido(hub):
    """Uma correção aberta depois do Manter (comparação diária de antes desta regra) sai da fila e não é aprovada."""
    dev, dba = target(hub, "dev"), client_as(hub, 1002)
    drifted(hub, dev)
    rid = keep(dba, dev).json()["id"]
    fix = drifted(hub, dev)
    assert fix not in [f["id"] for f in dba.get(f"{API}/drift-fixes").json()["items"]]
    r = dba.post(f"{API}/drift-fixes/{fix}/decision", json={"decision": "approved"})
    assert r.status_code == 409 and f"#{rid}" in r.json()["detail"]
    sql(hub, "UPDATE requests SET status = 'rejected' WHERE id = %s", (rid,))      # desistiu de manter: volta a valer
    assert fix in [f["id"] for f in dba.get(f"{API}/drift-fixes").json()["items"]]


def test_manter_vale_para_o_vermelho(hub):
    dev = target(hub, "dev")
    drifted(hub, dev, color="red")
    assert keep(client_as(hub, 1002), dev).status_code == 201


def test_sem_drift_ou_sem_sql_e_409(hub):
    dev, dba = target(hub, "dev"), client_as(hub, 1002)
    r = keep(dba, dev)
    assert r.status_code == 409 and "Não há drift" in r.json()["detail"]
    drifted(hub, dev, items=[{**ITEM, "accept_sql": None}])
    r = keep(dba, dev)
    assert r.status_code == 409 and "table iam.member" in r.json()["detail"]
    sql(hub, "DELETE FROM drift_checks")
    old = {k: v for k, v in ITEM.items() if k != "accept_sql"}               # comparação de antes de guardar
    drifted(hub, dev, items=[old])
    r = keep(dba, dev)
    assert r.status_code == 409 and "Verificar agora" in r.json()["detail"]


def test_demanda_invalida_e_400(hub):
    dev = target(hub, "dev")
    drifted(hub, dev)
    assert keep(client_as(hub, 1002), dev, jira_issue="nao é chave").status_code in (400, 422)
