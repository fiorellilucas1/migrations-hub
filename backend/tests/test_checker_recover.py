"""Recuperação de checks interrompidos no checker: o check `running` sem checker vivo vira `error` na subida,
e o que outro checker está rodando agora (lock do check preso) fica como está.

Só banco do hub: roda no pytest da API, sem Liquibase nem check-db (o check em si é trocado por um falso).
"""
import os
import uuid

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app import checks
from app.db import CONN_OPTIONS
from app.checker import run as checker
from app.checker.run import LOCK, UNLOCK, INTERRUPTED, Outcome, CheckerConfig, recover_interrupted, run_check_one


def connect():
    return psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                           options=CONN_OPTIONS)


@pytest.fixture()
def hub():
    with connect() as c:
        yield c


@pytest.fixture()
def other():
    """A conexão de outro checker."""
    with connect() as c:
        yield c


def new_request(hub, status="checking"):
    dev = hub.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    return hub.execute("""INSERT INTO requests (requester_id, title, mode, scope, input, status)
                          VALUES (%s, 'Check interrompido', 'sql', 'whitelabel', %s, %s) RETURNING id""",
                       (dev, Jsonb({"sql": "SELECT 1;"}), status)).fetchone()["id"]


def new_migration(hub, rid):
    sha = uuid.uuid4().hex + uuid.uuid4().hex[:8]
    return hub.execute("""INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha)
                          VALUES (%s, %s, %s, 'whitelabel', 'local:x', %s) RETURNING id""",
                       (rid, f"r{rid}-{sha[:6]}", f"changelogs/whitelabel/r{rid}_{sha[:6]}.yaml", sha)).fetchone()["id"]


def running_check(hub, mid):
    [cr] = checks.enqueue(hub, mid, "whitelabel")
    hub.execute("UPDATE check_runs SET status = 'running', started_at = now(), progress = '[]' WHERE id = %s", (cr,))
    return cr


def check(hub, cr):
    return hub.execute("SELECT * FROM check_runs WHERE id = %s", (cr,)).fetchone()


def status(hub, rid):
    return hub.execute("SELECT status FROM requests WHERE id = %s", (rid,)).fetchone()["status"]


def test_check_orfao_vira_error_e_a_requisicao_volta_a_awaiting_checks(hub):
    rid = new_request(hub)
    cr = running_check(hub, new_migration(hub, rid))
    assert recover_interrupted(hub) >= 1
    c = check(hub, cr)
    assert c["status"] == "error" and c["finished_at"] is not None and c["progress"] is None
    assert c["result"]["error"] == INTERRUPTED
    assert status(hub, rid) == "awaiting_checks"
    # O "testar agora" (rerun_checks) recusa só com check queued/running: agora pode rodar de novo.
    assert not hub.execute("SELECT 1 FROM check_runs WHERE migration_id = %s AND status IN ('queued', 'running')",
                           (c["migration_id"],)).fetchone()
    # Sem decisão automática: é problema do hub, não da migration.
    assert not hub.execute("SELECT 1 FROM decisions WHERE check_run_id = %s", (cr,)).fetchone()


def test_check_que_outro_checker_esta_rodando_fica_como_esta(hub, other):
    rid = new_request(hub)
    cr = running_check(hub, new_migration(hub, rid))
    assert other.execute(LOCK, (cr,)).fetchone()["ok"]   # o outro checker pegou este check
    try:
        recover_interrupted(hub)
        assert check(hub, cr)["status"] == "running"
        assert status(hub, rid) == "checking"
    finally:
        other.execute(UNLOCK, (cr,))
    # O outro checker caiu (soltou o lock sem gravar): na próxima subida, o check é recuperado.
    recover_interrupted(hub)
    assert check(hub, cr)["status"] == "error"


def test_commit_antigo_nao_mexe_na_requisicao(hub):
    rid = new_request(hub)
    old = running_check(hub, new_migration(hub, rid))
    new_migration(hub, rid)   # correção: commit mais novo, com o check dele por vir
    recover_interrupted(hub)
    assert check(hub, old)["status"] == "error"
    assert status(hub, rid) == "checking"


def test_rodada_antiga_nao_mexe_na_requisicao(hub):
    rid = new_request(hub)
    mid = new_migration(hub, rid)
    old = running_check(hub, mid)
    checks.enqueue(hub, mid, "whitelabel")   # rodada nova do "testar agora", ainda na fila
    recover_interrupted(hub)
    assert check(hub, old)["status"] == "error"
    assert status(hub, rid) == "checking"


def test_checker_segura_o_lock_enquanto_roda(hub, other, monkeypatch):
    """Um checker que sobe enquanto outro roda um check não mata esse check."""
    rid = new_request(hub, status="awaiting_checks")
    [cr] = checks.enqueue(hub, new_migration(hub, rid), "whitelabel")
    seen = {}

    def fake_execute(cfg, conn, provider, job):
        seen["recovered"] = recover_interrupted(other)   # o outro checker subindo no meio
        seen["status"] = check(other, cr)["status"]
        return Outcome(error="InfraError: check falso")

    monkeypatch.setattr(checker, "execute", fake_execute)
    cfg = CheckerConfig(check_host="x", check_port=5432, check_user="x", check_password="x", baseline_path=None)
    assert run_check_one(hub, None, cfg, only_check_run_id=cr)
    assert seen["status"] == "running"
    c = check(hub, cr)
    assert c["status"] == "error" and c["result"]["error"] == "InfraError: check falso"   # o resultado do dono
    # Terminou e soltou o lock: outro checker consegue pegá-lo.
    assert other.execute(LOCK, (cr,)).fetchone()["ok"]
    other.execute(UNLOCK, (cr,))
