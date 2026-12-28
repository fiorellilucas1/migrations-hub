"""Alertas: os eventos que o fluxo grava (app.alerts.emit) nos pontos certos, só quando há regra ativa e sem repetir.

Cada teste liga uma regra para os eventos que quer ver e desfaz no fim; as regras semeadas e as dos outros testes
ficam como estavam (só as que o teste cria contam, porque o evento só é gravado com regra ativa para ele).
"""
import uuid

import pytest
from psycopg.types.json import Jsonb

from app.alerts import emit
from app.deployer.drift_job import Outcome, emit_check
from app.publisher import publish_one
from tests.test_api import API, GUIDED_OK, client_as, login, new_request, user_id
from tests.test_merge import approve, provider, ready_to_approve  # noqa: F401 (provider é fixture)
from tests.test_notifier import own_conn
from tests.test_review import client, decide, ready, sql  # noqa: F401 (client é fixture)
from tests.test_users import make_user
from tests.test_publisher import FailingProvider, conn, new_request as publisher_request, provider as git_provider, retry_now  # noqa: F401

BAD = {"operations": [{"type": "add_column", "table": "Member", "column": {"name": "email", "data_type": "varchar(255)"}}]}
TEMPLATE = {"title": "{{requisicao.id}}"}


def add_rule(run, event):
    return run("""INSERT INTO alert_rules (name, event, dm_requester, template) VALUES ('teste de emit', %s, false, %s)
                  RETURNING id""", (event, Jsonb(TEMPLATE)))[0]["id"]


@pytest.fixture()
def rules(client):
    """Liga uma regra por evento pedido (`rules("request.created", ...)`) e apaga as regras e os eventos no fim."""
    made: list[int] = []
    events: set[str] = set()

    def turn_on(*names):
        for name in names:
            made.append(add_rule(lambda q, p=(): sql(client, q, p), name))
            events.add(name)
    yield turn_on
    sql(client, "DELETE FROM alert_rules WHERE id = ANY(%s)", (made,))
    sql(client, "DELETE FROM alert_events WHERE event = ANY(%s) AND processed_at IS NULL", (list(events),))


def names(c, request_id):
    return [e["event"] for e in sql(c, "SELECT event FROM alert_events WHERE request_id = %s ORDER BY id", (request_id,))]


def created_edited(c, request_id):
    return [n for n in names(c, request_id) if n in ("request.created", "request.edited")]


# --- API ---------------------------------------------------------------------

def test_criar_e_corrigir_gravam_o_evento(client, rules):
    rules("request.created", "request.edited")
    ana = login(client)
    rid = new_request(ana, input=BAD).json()["id"]        # só dá para corrigir uma requisição que falhou na geração
    assert created_edited(client, rid) == ["request.created"]
    assert ana.patch(f"{API}/requests/{rid}", json={"input": GUIDED_OK}).status_code == 200
    assert created_edited(client, rid) == ["request.created", "request.edited"]
    [ev] = sql(client, "SELECT actor_user_id FROM alert_events WHERE request_id = %s AND event = 'request.edited'", (rid,))
    assert ev["actor_user_id"] == user_id(client, 1001)


def test_sem_regra_ativa_criar_nao_grava_evento(client):
    ligadas = [r["id"] for r in sql(client, "SELECT id FROM alert_rules WHERE enabled AND event = 'request.created'")]
    sql(client, "UPDATE alert_rules SET enabled = false WHERE id = ANY(%s)", (ligadas,))
    try:
        rid = new_request(login(client)).json()["id"]
        assert "request.created" not in names(client, rid)
    finally:
        sql(client, "UPDATE alert_rules SET enabled = true WHERE id = ANY(%s)", (ligadas,))


def test_falha_de_geracao_grava_criada_e_falha(client, rules):
    rules("request.created", "request.generation_failed")
    rid = new_request(login(client), input=BAD).json()["id"]
    assert names(client, rid) == ["request.created", "request.generation_failed"]
    [ev] = sql(client, "SELECT payload FROM alert_events WHERE request_id = %s AND event = 'request.generation_failed'", (rid,))
    assert "tabela 'Member' inválida" in ev["payload"]["error"]


def test_decisao_do_dba_grava_o_evento_com_quem_decidiu_e_o_motivo(client, rules):
    rules("request.approved", "request.rejected_dba")
    bia = user_id(client, 1002)
    ok, mig_ok = ready(client)
    assert decide(client_as(client, 1002), mig_ok, reason="Revisado").status_code == 201
    no, mig_no = ready(client, sha="b")   # depois: aprovar sem demanda fecha uma versão e testa de novo a fila
    assert decide(client_as(client, 1002), mig_no, "rejected", "Falta índice").status_code == 201
    assert names(client, ok) == ["request.approved"] and names(client, no) == ["request.rejected_dba"]
    [ev] = sql(client, "SELECT actor_user_id, payload FROM alert_events WHERE request_id = %s", (no,))
    assert (ev["actor_user_id"], ev["payload"]) == (bia, {"reason": "Falta índice"})


def test_merge_grava_o_evento_com_a_versao(client, provider, rules):  # noqa: F811
    rules("request.merged")
    rid, _ = ready_to_approve(client, provider, "Para a versão")
    assert approve(client_as(client, 1002), rid).status_code == 200
    [ev] = sql(client, "SELECT actor_user_id, payload FROM alert_events WHERE request_id = %s AND event = 'request.merged'", (rid,))
    assert ev["actor_user_id"] == user_id(client, 1002) and ev["payload"]["version"] >= 1


def test_trocar_permissao_grava_so_quando_algo_mudou(client, rules):
    rules("users.permissions_changed")
    gid, gestor_id = make_user(client, f"gestor-{uuid.uuid4().hex[:6]}", role="dba", can_manage_users=True)
    _, uid = make_user(client, f"alvo-{uuid.uuid4().hex[:6]}")
    cli = client_as(client, gid)
    assert cli.patch(f"{API}/users", json={"changes": [{"id": uid, "can_merge": True}]}).status_code == 200
    assert cli.patch(f"{API}/users", json={"changes": [{"id": uid, "can_merge": True}]}).status_code == 200  # sem mudança
    [ev] = sql(client, "SELECT * FROM alert_events WHERE subject_user_id = %s", (uid,))
    assert ev["actor_user_id"] == gestor_id
    assert ev["payload"] == {"changes": [{"field": "can_merge", "old": "false", "new": "true"}]}


# --- publisher ------------------------------------------------------------------

def test_publicacao_que_falha_avisa_so_na_primeira_vez(conn, git_provider, client, rules):  # noqa: F811
    rules("request.publish_failed")
    rid = publisher_request(conn)
    for _ in range(3):
        retry_now(conn, rid)
        publish_one(conn, FailingProvider(), only_request_id=rid)
    rows = conn.execute("SELECT payload FROM alert_events WHERE request_id = %s", (rid,)).fetchall()
    assert len(rows) == 1 and "remoto fora do ar" in rows[0]["payload"]["error"]
    # Publicou: o erro some. Uma falha nova, depois disso, é uma sequência nova e avisa de novo.
    retry_now(conn, rid)
    assert publish_one(conn, git_provider, only_request_id=rid) is True
    conn.execute("UPDATE requests SET status = 'awaiting_publish' WHERE id = %s", (rid,))
    publish_one(conn, FailingProvider(), only_request_id=rid)
    assert conn.execute("SELECT count(*) AS n FROM alert_events WHERE request_id = %s", (rid,)).fetchone()["n"] == 2


# --- drift (a regra de "só quando muda") --------------------------------------

@pytest.fixture()
def target(client, rules):
    rules("drift.detected", "drift.error")
    client_name = f"emit{uuid.uuid4().hex[:8]}"
    [t] = sql(client, "INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'dev', %s) "
                      "RETURNING id", (client_name, f"secret/{client_name}-dev"))
    yield t["id"]
    sql(client, "DELETE FROM target_databases WHERE id = %s", (t["id"],))


def drift_check(c, tid, status, color=None):
    return sql(c, "INSERT INTO drift_checks (target_database_id, status, color) VALUES (%s, %s, %s) RETURNING id",
               (tid, status, color))[0]["id"]


def events_of(c, tid):
    return [e["event"] for e in sql(c, "SELECT event FROM alert_events WHERE target_database_id = %s ORDER BY id", (tid,))]


def run_check(client, tid, status, color=None, *, skipped=False):
    """Grava uma comparação terminada e chama o alerta como o deployer faz, na mesma transação."""
    cid = drift_check(client, tid, status, color)
    with own_conn() as hub:
        with hub.transaction():
            emit_check(hub, tid, cid, Outcome(color=color, skipped=skipped))
    return cid


def test_drift_detectado_nao_repete_na_mesma_cor(client, target):
    run_check(client, target, "done", "yellow")
    run_check(client, target, "done", "yellow")
    assert events_of(client, target) == ["drift.detected"]
    run_check(client, target, "done", "red")                       # mudou de cor
    run_check(client, target, "done", "red")
    assert events_of(client, target) == ["drift.detected"] * 2
    run_check(client, target, "done", "ok")                        # voltou ao esperado: não avisa
    run_check(client, target, "done", "yellow")                    # e quando sai de novo, avisa
    assert events_of(client, target) == ["drift.detected"] * 3


def test_erro_de_comparacao_avisa_so_o_primeiro_da_sequencia(client, target):
    run_check(client, target, "error")
    run_check(client, target, "error")
    assert events_of(client, target) == ["drift.error"]
    run_check(client, target, "done", "ok")
    run_check(client, target, "error")
    assert events_of(client, target) == ["drift.error"] * 2


def test_comparacao_sem_v0_nao_avisa(client, target):
    cid = drift_check(client, target, "done", "ok")
    with own_conn() as hub:
        emit_check(hub, target, cid, Outcome(skipped=True))
    assert events_of(client, target) == []


def test_emit_dentro_da_transacao_desfeita_nao_deixa_evento(client, rules):
    rules("request.approved")
    ok, _ = ready(client)
    with pytest.raises(RuntimeError):
        with client.app.state.pool.connection() as c:
            emit(c, "request.approved", request_id=ok)
            raise RuntimeError("a mudança deu errado")
    assert names(client, ok) == []
