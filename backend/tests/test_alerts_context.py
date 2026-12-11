"""Alertas: os valores que o notifier monta de verdade (app.alerts.catalog.context) para deploy, drift e gestão,
e os filtros que dependem deles (ambiente, tipo, cor). Usa o mesmo Discord simulado e as mesmas fixtures do test_notifier."""
import uuid

import pytest
from psycopg.types.json import Jsonb

from tests.test_api import user_id
from tests.test_notifier import BASE_TEMPLATE, CANAL, delivered, do_emit, fan, linked, mk_rule, texts  # noqa: F401
from tests.test_review import client, ready, sql  # noqa: F401 (client é fixture)


def template(*variaveis):
    return {**BASE_TEMPLATE, "title": "T", "title_link": "", "description": "|".join("{{%s}}" % v for v in variaveis)}


def description(n):
    """A linha de descrição da mensagem, com as variáveis já trocadas."""
    return texts(n["message"])[0].split("\n", 1)[1]


@pytest.fixture()
def deploy(linked):  # noqa: F811
    """Um deploy que falhou em prod: versão mergeada de uma requisição da Ana, rodado pela Bia."""
    req, mig = ready(linked)
    [rel] = sql(linked, """INSERT INTO releases (scope, status, major, minor, closed_at)
                           SELECT 'whitelabel', 'closed', 1, coalesce(max(minor), 0) + 1, now() FROM releases
                           RETURNING id, minor""")
    sql(linked, "UPDATE migrations SET version_number = nextval('migration_version_seq'), merged_at = now(), merge_commit_sha = repeat('c', 40), release_id = %s WHERE id = %s", (rel["id"], mig))
    version = f"1.{rel['minor']}"
    name = f"ctx{uuid.uuid4().hex[:8]}"
    [t] = sql(linked, "INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'prod', %s) RETURNING id",
              (name, f"secret/{name}-prod"))
    [d] = sql(linked, """INSERT INTO deployments (migration_id, target_database_id, kind, status, executed_by, log,
                                                  started_at, finished_at)
                         VALUES (%s, %s, 'apply', 'failed', %s, E'linha 1\\nERROR: relation "x" does not exist',
                                 now() - interval '65 seconds', now()) RETURNING id""",
              (mig, t["id"], user_id(linked, 1002)))
    yield {"request": req, "version": version, "target": t["id"], "id": d["id"], "client": name}
    sql(linked, "DELETE FROM deployments WHERE id = %s", (d["id"],))
    sql(linked, "DELETE FROM target_databases WHERE id = %s", (t["id"],))
    sql(linked, "UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL, release_id = NULL WHERE id = %s", (mig,))
    sql(linked, "DELETE FROM releases WHERE id = %s", (rel["id"],))


def test_deploy_que_falhou_traz_banco_versao_duracao_e_erro(linked, deploy):  # noqa: F811
    rule = mk_rule(linked, "deploy.failed", channel_id=CANAL, dm_requester=True, dm_actor=True,
                   template=template("ambiente", "banco", "versao", "tipo", "duracao", "erro", "quem_fez", "quem_pediu",
                                     "requisicao.id", "escopo"))
    do_emit(linked, "deploy.failed", deployment_id=deploy["id"], target_database_id=deploy["target"])
    fan()
    channel, *dms = delivered(linked, rule)
    expected = (f"prod|{deploy['client']} · prod|{deploy['version']}|deploy|1 min 5 s|"
                f'linha 1\nERROR: relation "x" does not exist|<@222>|<@111>|{deploy["request"]}|whitelabel')
    assert description(channel) == expected
    assert sorted(d["recipient_user_id"] for d in dms) == sorted([user_id(linked, 1001), user_id(linked, 1002)])
    assert {n["request_id"] for n in (channel, *dms)} == {deploy["request"]}


@pytest.mark.parametrize("conditions, delivers", [
    ({"environments": ["prod"]}, True), ({"environments": ["dev", "stg"]}, False),
    ({"kinds": ["apply"]}, True), ({"kinds": ["rollback"]}, False),
    ({"scopes": ["whitelabel"]}, True), ({"scopes": ["clientea"]}, False),
    ({"skip_self": True}, True),                       # quem rodou (Bia) não é quem pediu (Ana)
])
def test_filtros_do_deploy(linked, deploy, conditions, delivers):  # noqa: F811
    rule = mk_rule(linked, "deploy.failed", channel_id=CANAL, conditions=conditions, template=template("banco"))
    do_emit(linked, "deploy.failed", deployment_id=deploy["id"], target_database_id=deploy["target"])
    fan()
    assert bool(delivered(linked, rule)) is delivers


def test_deploy_pedido_traz_quantidade_versoes_e_motivo(linked, deploy):  # noqa: F811
    rule = mk_rule(linked, "deploy.queued", channel_id=CANAL, template=template("quantidade", "versoes", "motivo", "quem_fez"))
    do_emit(linked, "deploy.queued", deployment_id=deploy["id"], target_database_id=deploy["target"],
            actor_id=user_id(linked, 1002), count=2, versions=[36, 37], releases=["1.1", "1.2"], reason="furando a fila")
    fan()
    [n] = delivered(linked, rule)
    assert description(n) == "2|1.1, 1.2|furando a fila|<@222>"


def test_deploy_cancelado_traz_o_motivo_do_lote(linked, deploy):  # noqa: F811
    rule = mk_rule(linked, "deploy.canceled", channel_id=CANAL, template=template("quantidade", "motivo"))
    do_emit(linked, "deploy.canceled", deployment_id=deploy["id"], target_database_id=deploy["target"], count=3,
            reason="Não rodou: a versão 36 falhou antes (deploy #91).")
    fan()
    assert description(delivered(linked, rule)[0]) == "3|Não rodou: a versão 36 falhou antes (deploy #91)."


def test_evento_de_deploy_apagado_nao_gera_entrega(linked, deploy):  # noqa: F811
    rule = mk_rule(linked, "deploy.failed", channel_id=CANAL, template=template("banco"))
    do_emit(linked, "deploy.failed", deployment_id=deploy["id"], target_database_id=deploy["target"])
    sql(linked, "UPDATE alert_events SET deployment_id = NULL WHERE deployment_id = %s", (deploy["id"],))
    fan()
    assert delivered(linked, rule) == []


# --- drift -------------------------------------------------------------------

@pytest.fixture()
def drift(linked):  # noqa: F811
    name = f"dr{uuid.uuid4().hex[:8]}"
    [t] = sql(linked, "INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'dev', %s) RETURNING id",
              (name, f"secret/{name}-dev"))
    [c] = sql(linked, """INSERT INTO drift_checks (target_database_id, requested_by, status, color, items, log)
                         VALUES (%s, %s, 'done', 'yellow', %s, 'log da comparação') RETURNING id""",
              (t["id"], user_id(linked, 1002), Jsonb([{"kind": "column"}, {"kind": "index"}])))
    yield {"target": t["id"], "check": c["id"], "client": name}
    sql(linked, "DELETE FROM target_databases WHERE id = %s", (t["id"],))


def test_drift_detectado_traz_cor_diferencas_e_quem_pediu_a_comparacao(linked, drift):  # noqa: F811
    rule = mk_rule(linked, "drift.detected", channel_id=CANAL,
                   template=template("banco", "ambiente", "escopo", "cor", "diferencas", "quem_fez"))
    do_emit(linked, "drift.detected", target_database_id=drift["target"], drift_check_id=drift["check"])
    fan()
    [n] = delivered(linked, rule)
    assert description(n) == f"{drift['client']} · dev|dev|{drift['client']}|amarelo|2 diferenças|<@222>"
    assert n["request_id"] is None


@pytest.mark.parametrize("conditions, delivers", [
    ({"colors": ["yellow"]}, True), ({"colors": ["red"]}, False),
    ({"environments": ["dev"]}, True), ({"environments": ["prod"]}, False),
])
def test_filtros_do_drift(linked, drift, conditions, delivers):  # noqa: F811
    rule = mk_rule(linked, "drift.detected", channel_id=CANAL, conditions=conditions, template=template("banco"))
    do_emit(linked, "drift.detected", target_database_id=drift["target"], drift_check_id=drift["check"])
    fan()
    assert bool(delivered(linked, rule)) is delivers


def test_correcao_recusada_traz_o_motivo_e_quem_decidiu(linked, drift):  # noqa: F811
    [f] = sql(linked, """INSERT INTO drift_fixes (target_database_id, drift_check_id, script_sql, status, decided_by, reason)
                         VALUES (%s, %s, 'SELECT 1;', 'rejected', %s, 'foi de propósito') RETURNING id""",
              (drift["target"], drift["check"], user_id(linked, 1002)))
    rule = mk_rule(linked, "drift.fix_rejected", channel_id=CANAL, template=template("motivo", "quem_fez", "diferencas", "cor"))
    do_emit(linked, "drift.fix_rejected", target_database_id=drift["target"], drift_fix_id=f["id"])
    fan()
    assert description(delivered(linked, rule)[0]) == "foi de propósito|<@222>|2 diferenças|amarelo"


def test_comparacao_com_erro_traz_o_fim_do_log(linked, drift):  # noqa: F811
    sql(linked, "UPDATE drift_checks SET status = 'error', color = NULL, log = %s WHERE id = %s",
        ("x" * 2000 + "ERRO FINAL", drift["check"]))
    rule = mk_rule(linked, "drift.error", channel_id=CANAL, template=template("erro"))
    do_emit(linked, "drift.error", target_database_id=drift["target"], drift_check_id=drift["check"])
    fan()
    erro = description(delivered(linked, rule)[0])
    assert erro.startswith("…") and erro.endswith("ERRO FINAL") and len(erro) == 900


# --- gestão ------------------------------------------------------------------

def test_permissoes_alteradas_traz_quem_mudou_o_que(linked):  # noqa: F811
    rule = mk_rule(linked, "users.permissions_changed", channel_id=CANAL, template=template("usuario", "quem_fez", "mudancas"))
    do_emit(linked, "users.permissions_changed", subject_user_id=user_id(linked, 1001), actor_id=user_id(linked, 1002),
            changes=[{"field": "can_merge", "old": "false", "new": "true"}, {"field": "role", "old": "dev", "new": "dba"}])
    fan()
    assert description(delivered(linked, rule)[0]).startswith("<@111>|<@222>|can_merge: false → true")
    assert "role: dev → dba" in texts(delivered(linked, rule)[0]["message"])[0]
