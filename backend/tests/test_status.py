"""A tela Status (GET /status): o sinal de vida dos processos, o que cada um está fazendo e a fila dele. Só gestor."""
import os
import time
import uuid

import pytest
from psycopg.types.json import Jsonb

from app import heartbeat
from tests.test_api import API, client_as, login, user_id
from tests.test_deployments import hub, merged, target  # noqa: F401 (hub é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)
from tests.test_users import make_user


@pytest.fixture()
def gestor(hub):  # noqa: F811
    """Um gestor logado, sem sinal de nenhum processo e com as filas dos outros testes fora do caminho."""
    sql(hub, "DELETE FROM process_heartbeats")
    sql(hub, "DELETE FROM check_runs WHERE status IN ('queued', 'running')")
    sql(hub, "UPDATE requests SET status = 'merged' WHERE status = 'awaiting_publish'")
    sql(hub, "DELETE FROM notifications WHERE status = 'pending'")
    gid, _ = make_user(hub, f"gestor-{uuid.uuid4().hex[:6]}", role="dba", can_manage_users=True)
    yield client_as(hub, gid)
    sql(hub, "DELETE FROM process_heartbeats")


def status(cli):
    r = cli.get(f"{API}/status")
    assert r.status_code == 200, r.text
    return {p["service"]: p for p in r.json()["processes"]}


def beat(c, service, activity="idle", ago=0, n=1, **ref):
    sql(c, """INSERT INTO process_heartbeats (service, instance, pid, started_at, seen_at, activity, activity_since, ref)
              VALUES (%s, %s, 1, now() - make_interval(mins => %s), now() - make_interval(secs => %s), %s, now(), %s)""",
        (service, f"hub-{service}-{n}", 60 - n, ago, activity, Jsonb(ref)))


def new_request(c, title, status="awaiting_publish", **cols):
    extra = "".join(f", {k}" for k in cols)
    [r] = sql(c, f"""INSERT INTO requests (requester_id, title, mode, scope, input, status{extra})
                     VALUES (%s, %s, 'guided', 'whitelabel', '{{}}', %s{', %s' * len(cols)}) RETURNING id""",
              (user_id(c, 1001), title, status, *cols.values()))
    return r["id"]


def test_so_gestor(client):  # noqa: F811
    client.cookies.clear()
    assert client.get(f"{API}/status").status_code == 401
    assert login(client).get(f"{API}/status").status_code == 403


def test_sem_sinal(gestor, hub):  # noqa: F811
    s = status(gestor)
    assert list(s) == ["checker", "publisher", "deployer", "notifier"]
    assert {p["state"] for p in s.values()} == {"unknown"}
    beat(hub, "checker", ago=120)
    beat(hub, "notifier", "disabled")
    s = status(gestor)
    assert (s["checker"]["state"], s["checker"]["instance"]) == ("down", "hub-checker-1")
    assert s["notifier"]["state"] == "disabled"


def test_checker_mostra_o_check_e_a_fila(gestor, hub):  # noqa: F811
    _, mid = merged(hub)
    [running] = sql(hub, """INSERT INTO check_runs (migration_id, status, started_at, progress)
                            VALUES (%s, 'running', now(), %s) RETURNING id""",
                    (mid, Jsonb([{"name": "preparar", "status": "passed", "seconds": 3.2},
                                 {"name": "dry-run", "status": "passed", "seconds": 1.0}])))
    sql(hub, "INSERT INTO check_runs (migration_id, status) VALUES (%s, 'queued'), (%s, 'queued')", (mid, mid))
    beat(hub, "checker", "check", check_run_id=running["id"])
    r = status(gestor)["checker"]
    assert r["state"] == "working"
    assert [(s["name"], s["status"]) for s in r["now"]["steps"]] == [
        ("preparar", "passed"), ("dry-run", "passed"), ("lint", "running"),
        ("aplicar", "todo"), ("desfazer", "todo"), ("reaplicar", "todo")]
    assert r["now"]["title"].endswith("Versão de teste") and "commit" in r["now"]["detail"]
    assert r["queue_count"] == 2 and len(r["queue"]) == 2


def test_varias_instancias_do_checker(gestor, hub):  # noqa: F811
    """A principal parada, uma extra trabalhando e o sinal velho de um contêiner que não existe mais."""
    _, mid = merged(hub)
    [cr] = sql(hub, "INSERT INTO check_runs (migration_id, status, started_at, progress) "
                    "VALUES (%s, 'running', now(), '[]') RETURNING id", (mid,))
    beat(hub, "checker")
    beat(hub, "checker", "check", n=2, check_run_id=cr["id"])
    beat(hub, "checker", "check", n=3, ago=120, check_run_id=cr["id"])
    c = status(gestor)["checker"]
    assert [(i["instance"], i["state"]) for i in c["instances"]] == [
        ("hub-checker-1", "idle"), ("hub-checker-2", "working")]
    assert c["instances"][0]["now"] is None
    assert (c["state"], c["instance"]) == ("working", "hub-checker-2")   # o cartão mostra a que trabalha
    assert c["now"] == c["instances"][1]["now"] and c["now"]["kind"] == "check"


def test_checker_historico_e_ultimos(gestor, hub):  # noqa: F811
    _, mid = merged(hub)
    for st in ("succeeded", "failed", "error"):
        sql(hub, """INSERT INTO check_runs (migration_id, status, result, started_at, finished_at)
                    VALUES (%s, %s, '{}', now() - interval '60 seconds', now())""", (mid, st))
    r = status(gestor)["checker"]
    assert [x["ok"] for x in r["history"]][-3:].count(False) == 1     # só o erro do hub é vermelho
    assert {x["outcome"] for x in r["recent"][:3]} == {"ok", "rejected", "error"}
    assert r["avg_seconds"] > 0          # a média é dos últimos 30 (os outros testes também deixam checks)


def test_publisher_fila_e_erro_de_git(gestor, hub):  # noqa: F811
    ok = new_request(hub, "Publica já")
    ruim = new_request(hub, "Deu ruim no push", publish_error="! [rejected] (non-fast-forward)")
    beat(hub, "publisher", "publish", request_id=ok, step="git")
    w = status(gestor)["publisher"]
    assert w["now"]["kind"] == "publish" and w["now"]["branch"] == f"migration/{ok}-publica-ja"
    assert [(s["name"], s["status"]) for s in w["now"]["steps"]] == [
        ("arquivo", "passed"), ("commit e push", "running"), ("check na fila", "todo")]
    assert [q["request_id"] for q in w["queue"]] == [ruim]           # a de agora não conta na fila
    assert w["queue"][0]["error"].startswith("! [rejected]")
    assert [a["request_id"] for a in w["attention"]] == [ruim]


def test_deployer_mostra_o_lote_por_versao(gestor, hub):  # noqa: F811
    tid = target(hub, "dev")
    mids = [merged(hub)[1] for _ in range(3)]
    ids = sql(hub, """INSERT INTO deployments (migration_id, target_database_id, kind, status, executed_by, created_at)
                      SELECT m, %s, 'apply', s, %s, '2026-01-01 10:00+00'
                      FROM unnest(%s::bigint[], %s::text[]) AS x(m, s) RETURNING id""",
              (tid, user_id(hub, 1002), mids, ["succeeded", "running", "queued"]))
    beat(hub, "deployer", "deploy", deployment_id=ids[1]["id"], target_database_id=tid)
    d = status(gestor)["deployer"]
    dep = d["now"]["deploy"]
    assert (dep["kind"], dep["done"], dep["total"]) == ("apply", 1, 3)
    assert [g["total"] for g in dep["segments"]] == [1, 1, 1]           # sem versão: uma por requisição
    assert d["now"]["title"] == "clientea · dev"
    assert d["queue_count"] == 0                                        # o resto do lote de agora não é fila


def test_sinal_grava_e_conta_o_passo(hub):  # noqa: F811
    sql(hub, "DELETE FROM process_heartbeats")
    hb = heartbeat.Heartbeat("publisher", os.environ["HUB_DATABASE_URL"], interval=0.05).start()
    try:
        hb.doing("publish", request_id=7, step="arquivo")
        since = hb.snapshot()["since"]
        hb.step("git")
        assert hb.snapshot()["since"] == since                         # o passo não reinicia o "desde"
        for _ in range(100):
            rows = sql(hub, "SELECT activity, ref FROM process_heartbeats WHERE service = 'publisher'")
            if rows and rows[0]["ref"].get("step") == "git":
                break
            time.sleep(0.05)
        assert rows == [{"activity": "publish", "ref": {"request_id": 7, "step": "git"}}]
    finally:
        hb.stop()
        sql(hub, "DELETE FROM process_heartbeats")


def test_instancia_extra_apaga_o_sinal_ao_sair(hub):  # noqa: F811
    sql(hub, "DELETE FROM process_heartbeats")
    hb = heartbeat.Heartbeat("checker", os.environ["HUB_DATABASE_URL"], interval=0.05, slot=2).start()

    def rows():
        return [r["instance"] for r in sql(hub, "SELECT instance FROM process_heartbeats WHERE service = 'checker'")]
    for _ in range(100):
        if rows():
            break
        time.sleep(0.05)
    assert rows() == [hb.instance] and hb.instance.endswith("/2")
    hb.leave()
    assert rows() == []


def test_sem_start_nao_faz_nada():
    heartbeat._current = None
    heartbeat.doing("check", check_run_id=1)
    heartbeat.step("lint")
    heartbeat.idle()
