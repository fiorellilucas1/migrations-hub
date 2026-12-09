"""Alertas do deployer: deploy concluído, deploy que falhou, lote cancelado (um alerta só) e deploy interrompido.

Só roda no container do deployer (Liquibase e target-db de verdade), como o test_deployer_integration:
    docker compose run --rm hub-deployer pytest tests/test_alerts_deployer.py
"""
import pytest
from psycopg.types.json import Jsonb

from app.deployer.run import deploy_one, recover_interrupted
from tests.test_deployer_integration import cfg, dep, hub, provider, pytestmark, queue, tdb, version  # noqa: F401

EVENTS = ("deploy.succeeded", "deploy.failed", "deploy.canceled")


@pytest.fixture()
def rules(hub, tdb):  # noqa: F811
    """Uma regra ativa para cada evento de deploy; os eventos do banco de destino do teste somem com ele."""
    ids = [hub.execute("""INSERT INTO alert_rules (name, event, dm_requester, template)
                          VALUES ('teste do deployer', %s, false, %s) RETURNING id""",
                       (e, Jsonb({"title": "{{banco}}"}))).fetchone()["id"] for e in EVENTS]
    yield
    hub.execute("DELETE FROM alert_rules WHERE id = ANY(%s)", (ids,))
    hub.execute("DELETE FROM alert_events WHERE target_database_id = %s", (tdb["id"],))


def emitted(hub, tdb):  # noqa: F811
    return hub.execute("SELECT event, deployment_id, payload FROM alert_events WHERE target_database_id = %s ORDER BY id",
                       (tdb["id"],)).fetchall()


def test_deploy_concluido_grava_o_evento(hub, provider, cfg, tdb, rules):  # noqa: F811
    [d] = queue(hub, tdb, version(hub, provider, tdb, "CREATE TABLE iam.alerta_ok (id int);"))
    assert deploy_one(hub, provider, cfg)
    assert [(e["event"], e["deployment_id"]) for e in emitted(hub, tdb)] == [("deploy.succeeded", d)]


def test_falha_grava_um_evento_de_falha_e_um_so_do_lote_cancelado(hub, provider, cfg, tdb, rules):  # noqa: F811
    v1 = version(hub, provider, tdb, "ALTER TABLE iam.nao_existe ADD COLUMN x int;")
    v2 = version(hub, provider, tdb, "CREATE TABLE iam.alerta_2 (id int);", "DROP TABLE iam.alerta_2;")
    v3 = version(hub, provider, tdb, "CREATE TABLE iam.alerta_3 (id int);", "DROP TABLE iam.alerta_3;")
    d1, d2, _ = queue(hub, tdb, v1, v2, v3)
    assert deploy_one(hub, provider, cfg)
    [failed, canceled] = emitted(hub, tdb)
    assert (failed["event"], failed["deployment_id"]) == ("deploy.failed", d1)
    assert (canceled["event"], canceled["deployment_id"], canceled["payload"]["count"]) == ("deploy.canceled", d2, 2)
    assert f"deploy #{d1}" in canceled["payload"]["reason"]


def test_deploy_interrompido_grava_falha_e_cancelamento(hub, provider, cfg, tdb, rules):  # noqa: F811
    d1, d2 = queue(hub, tdb, version(hub, provider, tdb, "CREATE TABLE iam.alerta_r (id int);"),
                   version(hub, provider, tdb, "CREATE TABLE iam.alerta_r2 (id int);"))
    hub.execute("UPDATE deployments SET status = 'running', started_at = now() WHERE id = %s", (d1,))
    assert recover_interrupted(hub) >= 1
    assert [(e["event"], e["deployment_id"]) for e in emitted(hub, tdb)] == [("deploy.failed", d1), ("deploy.canceled", d2)]
