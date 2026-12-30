"""Scaling pela fila (app/scaler.py): quando sobe, até quanto, quando a extra sai e o que acontece se ela cai.

Só banco do hub: as instâncias são processos falsos (`python -c`), sem Liquibase nem check-db.
"""
import os
import sys

import pytest

from app import checks, scaler
from app.checker import run as checker
from app.deployer import run as deployer
from tests.test_checker_recover import hub, new_migration, new_request  # noqa: F401 (hub é fixture)
from tests.test_deployments import hub as api_hub, merged, target  # noqa: F401 (api_hub é fixture)
from tests.test_review import client  # noqa: F401 (o api_hub usa)

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]


@pytest.fixture()
def make():
    made = []

    def _make(waiting, limit=4, command=SLEEP, recover=lambda conn: None):
        s = scaler.Scaler("x", limit, lambda conn, secs: waiting["n"], recover, command=command, wait_seconds=10)
        made.append(s)
        return s
    yield _make
    for s in made:
        for p in s.extras.values():
            p.kill()
            p.wait()


def test_sobe_uma_por_trabalho_parado_ate_o_limite(make):
    q = {"n": 0}
    s = make(q)
    s.tick(None)
    assert s.extras == {}                 # ninguém esperando: fica só a principal
    q["n"] = 1
    s.tick(None)
    assert list(s.extras) == [2]
    q["n"] = 50
    s.tick(None)
    s.tick(None)
    assert sorted(s.extras) == [2, 3, 4]  # 4 com a principal


def test_limite_1_nao_sobe_nada(make):
    s = make({"n": 50}, limit=1)
    s.tick(None)
    assert s.extras == {}


def test_a_extra_sabe_o_numero_dela(make):
    s = make({"n": 1}, command=[sys.executable, "-c",
                                "import os, sys; sys.exit(0 if os.environ['HUB_SCALE_SLOT'] == '2' else 1)"])
    s.tick(None)
    assert s.extras[2].wait(timeout=20) == 0


def test_a_que_saiu_libera_a_vaga_sem_recuperar(make):
    recovered, q = [], {"n": 1}
    s = make(q, command=[sys.executable, "-c", ""], recover=recovered.append)
    s.tick(None)
    s.extras[2].wait(timeout=20)
    s.tick(None)
    assert 2 in s.extras and recovered == []      # a fila voltou a atrasar: sobe na mesma vaga


def test_a_que_caiu_e_recuperada_e_a_vaga_descansa(make):
    calls, q = [], {"n": 1}

    def recover(conn):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("banco fora")
    s = make(q, limit=2, command=[sys.executable, "-c", "raise SystemExit(3)"], recover=recover)
    s.tick(None)
    s.extras[2].wait(timeout=20)
    with pytest.raises(RuntimeError):
        s.tick(None)
    s.tick(None)                                  # a recuperação que falhou é tentada de novo
    s.tick(None)
    assert len(calls) == 2 and s.extras == {}


def test_extra_trabalha_ate_a_fila_ficar_vazia():
    jobs = [True, True, RuntimeError("tropeço"), True]
    done = []

    def work():
        if not jobs:
            return False
        j = jobs.pop(0)
        if isinstance(j, Exception):
            raise j
        done.append(1)
        return j
    scaler.run_extra(work, poll=0.01, idle_seconds=0.1)
    assert len(done) == 3


def test_limite_do_ambiente(monkeypatch):
    monkeypatch.delenv("HUB_CHECKER_MAX", raising=False)
    assert scaler.limit_from_env("HUB_CHECKER_MAX", 4) == 4
    for value, limit in (("", 4), ("6", 6), ("0", 1)):
        monkeypatch.setenv("HUB_CHECKER_MAX", value)
        assert scaler.limit_from_env("HUB_CHECKER_MAX", 4) == limit


def test_so_conta_check_parado_ha_mais_que_a_espera(hub):  # noqa: F811
    before = checker.waiting(hub, 10)
    mid = new_migration(hub, new_request(hub))
    [new] = checks.enqueue(hub, mid, "whitelabel")
    [old] = checks.enqueue(hub, mid, "whitelabel")
    try:
        hub.execute("UPDATE check_runs SET created_at = now() - interval '11 seconds' WHERE id = %s", (old,))
        assert checker.waiting(hub, 10) == before + 1
        hub.execute("UPDATE check_runs SET status = 'running', started_at = now() WHERE id = %s", (old,))
        assert checker.waiting(hub, 10) == before
    finally:
        hub.execute("DELETE FROM check_runs WHERE id = ANY(%s)", ([new, old],))


def test_deployer_conta_bancos_e_nao_deploys(hub, api_hub):  # noqa: F811
    before = deployer.waiting(hub, 10)
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    mids = [merged(api_hub)[1] for _ in range(3)]
    a, b = target(api_hub, "dev"), target(api_hub, "prod")

    def queue(tid):
        return [hub.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by, created_at)
                               VALUES (%s, %s, 'apply', %s, now() - interval '1 minute') RETURNING id""",
                            (m, tid, dba)).fetchone()["id"] for m in mids]
    ids = queue(a) + queue(b)
    try:
        assert deployer.waiting(hub, 10) == before + 2
        hub.execute("UPDATE deployments SET status = 'running', started_at = now() WHERE id = %s", (ids[0],))
        assert deployer.waiting(hub, 10) == before + 1     # o banco ocupado não precisa de outra instância
    finally:
        hub.execute("DELETE FROM deployments WHERE id = ANY(%s)", (ids,))


def test_deploy_que_terminou_na_hora_nao_e_recuperado(hub, api_hub):  # noqa: F811
    """O dono grava o fim entre a leitura dos `running` e o lock: não vira falha nem cancela o resto da fila."""
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    tid = target(api_hub, "dev")
    d1, d2 = [hub.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by)
                             VALUES (%s, %s, 'apply', %s) RETURNING id""", (merged(api_hub)[1], tid, dba)).fetchone()["id"]
              for _ in range(2)]
    hub.execute("UPDATE deployments SET status = 'running', started_at = now() WHERE id = %s", (d1,))

    class Racing:
        """A conexão da recuperação: no primeiro lock deste banco, o dono acaba de terminar."""
        def execute(self, q, params=()):
            if q == deployer.LOCK and params == (tid,):
                hub.execute("UPDATE deployments SET status = 'succeeded', finished_at = now() WHERE id = %s", (d1,))
            return hub.execute(q, params)

        def transaction(self):
            return hub.transaction()
    try:
        deployer.recover_interrupted(Racing())
        rows = hub.execute("SELECT id, status FROM deployments WHERE id = ANY(%s) ORDER BY id", ([d1, d2],)).fetchall()
        assert [r["status"] for r in rows] == ["succeeded", "queued"]
        assert not hub.execute("SELECT 1 FROM alert_events WHERE deployment_id = ANY(%s)", ([d1, d2],)).fetchone()
    finally:
        hub.execute("DELETE FROM deployments WHERE id = ANY(%s)", ([d1, d2],))
