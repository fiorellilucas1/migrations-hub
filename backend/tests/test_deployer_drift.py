"""Drift de ponta a ponta no deployer: banco de destino de verdade (target-db), esperado e cópia no check-db.

Cada teste cria um banco de destino com o schema do laboratório (tests/fixtures/drift/lab_base.sql, que faz o papel
da v0 do escopo), roda um DDL fora do hub e confere a cor da comparação.
Só roda no container do deployer:
    docker compose run --rm hub-deployer pytest tests/test_deployer_drift.py
"""
import os
import shutil
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql as psql

from app.deployer import drift_job, targets
from app.deployer.run import deploy_one
from app.checker.run import _local_source
from tests.test_deployer_integration import admin_conn, cfg, hub, provider, queue, version  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("liquibase") is None or not os.environ.get("HUB_TARGET_CLIENTEA_DEV_PASSWORD")
                                or not os.environ.get("HUB_CHECK_DB_PASSWORD"), reason="só no container do deployer")

BASE_SQL = Path(__file__).parent / "fixtures" / "drift" / "lab_base.sql"


@pytest.fixture()
def rcfg():
    return drift_job.checker_config()


@pytest.fixture()
def tdb(hub, monkeypatch, rcfg):  # noqa: F811
    """Banco de destino com o schema do laboratório e a v0 do escopo apontando para o mesmo arquivo."""
    client = f"dr{uuid.uuid4().hex[:8]}"
    name = f"drifttest_{client}"
    with admin_conn() as admin:
        admin.execute(psql.SQL("CREATE DATABASE {}").format(psql.Identifier(name)))
    a = targets.resolve("secret/clientea-dev")
    prefix = targets.env_prefix(f"secret/{client}-dev")
    for k, v in (("HOST", a.host), ("PORT", str(a.port)), ("DATABASE", name), ("USER", a.user),
                 ("PASSWORD", a.password)):
        monkeypatch.setenv(prefix + k, v)
    t = targets.resolve(f"secret/{client}-dev")
    run(t, BASE_SQL.read_text())
    src = _local_source(BASE_SQL, "lab_base.sql")
    monkeypatch.setattr(drift_job, "choose_baseline", lambda *_: src)
    hub.execute("DELETE FROM drift_checks")
    tid = hub.execute("INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'dev', %s) "
                      "RETURNING id", (client, f"secret/{client}-dev")).fetchone()["id"]
    info = {"id": tid, "client": client, "target": t, "migrations": []}
    yield info
    hub.execute("DELETE FROM drift_checks WHERE target_database_id = %s", (tid,))
    hub.execute("DELETE FROM deployments WHERE target_database_id = %s", (tid,))
    hub.execute("DELETE FROM target_databases WHERE id = %s", (tid,))
    if info["migrations"]:
        hub.execute("UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL "
                    "WHERE id = ANY(%s)", (info["migrations"],))
    with admin_conn() as admin:
        admin.execute(psql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(psql.Identifier(name)))
    with rcfg.admin_conn() as admin:
        for (db,) in admin.execute("SELECT datname FROM pg_database WHERE datname LIKE %s",
                                   (f"drift\\_t{tid}\\_%",)).fetchall():
            admin.execute(psql.SQL("ALTER DATABASE {} WITH IS_TEMPLATE false").format(psql.Identifier(db)))
            admin.execute(psql.SQL("DROP DATABASE {} WITH (FORCE)").format(psql.Identifier(db)))


def run(t: targets.Target, text: str) -> None:
    with psycopg.connect(host=t.host, port=t.port, dbname=t.database, user=t.user, password=t.password,
                         autocommit=True) as c:
        c.execute(text)


def compare(hub, provider, rcfg, tdb):  # noqa: F811
    hub.execute("INSERT INTO drift_checks (target_database_id) VALUES (%s)", (tdb["id"],))
    assert drift_job.check_one(hub, provider, rcfg)
    row = hub.execute("SELECT * FROM drift_checks WHERE target_database_id = %s ORDER BY id DESC LIMIT 1",
                      (tdb["id"],)).fetchone()
    assert row["status"] == "done", row["log"]
    return row


def test_sem_drift_fica_ok(hub, provider, rcfg, tdb):  # noqa: F811
    row = compare(hub, provider, rcfg, tdb)
    assert (row["color"], row["items"], row["expected_versions"]) == ("ok", [], [])


def test_coluna_nova_vazia_fica_amarela_com_a_volta(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person ADD COLUMN phone varchar(20);")
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "yellow", row["reasons"]
    assert "DROP COLUMN phone" in row["script_sql"]
    assert [i["object_key"] for i in row["items"]] == ["iam.feng_person"]
    assert "ADD COLUMN phone" in row["items"][0]["accept_sql"]          # o "Manter no banco" usa
    assert "volta testada na cópia" in row["log"]


def test_coluna_nova_com_dados_fica_vermelha(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person ADD COLUMN phone varchar(20);"
                       "UPDATE iam.feng_person SET phone = '21999999999';")
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "red"
    assert any("phone" in r and "tem dados" in r for r in row["reasons"]), row["reasons"]


def test_coluna_apagada_fica_vermelha(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE loy.feng_subscription DROP COLUMN sector CASCADE;")
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "red"
    assert any("sector" in r and "apagada" in r for r in row["reasons"]), row["reasons"]


@pytest.mark.parametrize("ddl, column", [
    ("ALTER TABLE iam.feng_external_user ALTER COLUMN username TYPE varchar(200);"
     "UPDATE iam.feng_external_user SET username = repeat('a', 150);", "username"),                  # cortaria
    ("ALTER TABLE loy.feng_plan ALTER COLUMN price TYPE numeric(12,4);"
     "UPDATE loy.feng_plan SET price = 10.1234;", "price"),                                          # arredondaria
    ("ALTER TABLE iam.feng_person ALTER COLUMN birth_date TYPE timestamp;"
     "UPDATE iam.feng_person SET birth_date = birth_date + interval '13 hours';", "birth_date"),     # perderia a hora
    ("ALTER TABLE loy.feng_plan ALTER COLUMN price DROP DEFAULT; ALTER TABLE loy.feng_plan ALTER COLUMN price TYPE text;"
     "UPDATE loy.feng_plan SET price = 'grátis';", "price"),                                         # nem converte
])
def test_mudanca_de_tipo_que_altera_dados_fica_vermelha(hub, provider, rcfg, tdb, ddl, column):  # noqa: F811
    run(tdb["target"], ddl)
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "red"
    assert any(column in r and "altera" in r for r in row["reasons"]), row["reasons"]
    assert fixes(hub, tdb) == []


def test_mudanca_de_tipo_que_cabe_no_tipo_antigo_fica_amarela(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE loy.feng_plan ALTER COLUMN price TYPE numeric(12,4);")   # 99.9000 volta a 99.90
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "yellow", row["reasons"]


@pytest.mark.parametrize("ddl, what", [
    ("ALTER TABLE iam.feng_person ALTER COLUMN email DROP NOT NULL;"
     "INSERT INTO iam.feng_person (name) VALUES ('sem email');", "NOT NULL de iam.feng_person.email"),
    ("ALTER TABLE iam.feng_person DROP CONSTRAINT uq_person_email;"
     "UPDATE iam.feng_person SET email = 'p1@x.com' WHERE id = 2;", "uq_person_email"),
    ("ALTER TABLE iam.feng_person DROP CONSTRAINT ck_person_document;"
     "UPDATE iam.feng_person SET document = 'abc' WHERE id = 1;", "ck_person_document"),
    ("ALTER TABLE loy.feng_subscription DROP CONSTRAINT fk_subscription_plan;"
     "INSERT INTO loy.feng_subscription (person_id, plan_id, started_at) VALUES (1, 99, '2026-01-01');",
     "fk_subscription_plan"),
    ("ALTER TABLE iam.feng_external_user DROP CONSTRAINT feng_external_user_pkey;"
     "UPDATE iam.feng_external_user SET id = 1 WHERE id = 2;", "feng_external_user_pkey"),
])
def test_constraint_que_os_dados_nao_aceitam_de_volta_fica_vermelha(hub, provider, rcfg, tdb, ddl, what):  # noqa: F811
    run(tdb["target"], ddl)
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "red"
    assert any(what in r and "não passam" in r for r in row["reasons"]), row["reasons"]
    assert fixes(hub, tdb) == []


def test_constraint_apagada_com_dados_bons_fica_amarela(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person DROP CONSTRAINT uq_person_email, DROP CONSTRAINT ck_person_document;"
                       "ALTER TABLE loy.feng_subscription DROP CONSTRAINT fk_subscription_plan;")
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "yellow", row["reasons"]


def test_rename_de_coluna_usada_em_check_fica_amarelo(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE loy.feng_subscription RENAME COLUMN started_at TO start_date;")
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "yellow", row["reasons"]


def test_funcao_de_event_trigger_fica_vermelha(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "CREATE FUNCTION iam.fn_ev() RETURNS event_trigger LANGUAGE plpgsql AS $$ BEGIN END $$;"
                       "CREATE EVENT TRIGGER trg_ev ON ddl_command_end EXECUTE FUNCTION iam.fn_ev();")
    try:
        row = compare(hub, provider, rcfg, tdb)
        assert row["color"] == "red"
        assert any("trg_ev" in r for r in row["reasons"]), row["reasons"]
    finally:
        run(tdb["target"], "DROP EVENT TRIGGER trg_ev;")


def test_tabela_apagada_fica_vermelha(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "DROP TABLE loy.feng_plan CASCADE;")
    row = compare(hub, provider, rcfg, tdb)
    assert row["color"] == "red"


def test_auditoria_de_ddl_nao_e_drift(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], """
        CREATE SCHEMA auditoria;
        CREATE TABLE auditoria.ddl_comando (id bigserial PRIMARY KEY, tag text);
        CREATE FUNCTION auditoria.fn_ddl() RETURNS event_trigger LANGUAGE plpgsql AS $$
        BEGIN INSERT INTO auditoria.ddl_comando (tag) VALUES (tg_tag); END $$;
        CREATE EVENT TRIGGER trg_auditoria_ddl ON ddl_command_end EXECUTE FUNCTION auditoria.fn_ddl();
    """)
    try:
        row = compare(hub, provider, rcfg, tdb)
        assert row["color"] == "ok", row["items"]
    finally:
        run(tdb["target"], "DROP EVENT TRIGGER trg_auditoria_ddl;")


def test_esperado_tem_as_versoes_aplicadas(hub, provider, cfg, rcfg, tdb):  # noqa: F811
    m = version(hub, provider, tdb, "CREATE TABLE iam.feng_note (id bigint PRIMARY KEY, body text);",
                rollback="DROP TABLE iam.feng_note;", scope=tdb["client"])
    [d] = queue(hub, tdb, m)
    assert deploy_one(hub, provider, cfg, only_deployment_id=d)
    row = compare(hub, provider, rcfg, tdb)
    assert (row["color"], row["expected_versions"]) == ("ok", [m["version_number"]]), row["items"]


def test_fila_espera_o_deploy_do_banco(hub, provider, rcfg, tdb):  # noqa: F811
    hub.execute("INSERT INTO drift_checks (target_database_id) VALUES (%s)", (tdb["id"],))
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    m = version(hub, provider, tdb, "SELECT 1;", scope=tdb["client"])
    hub.execute("INSERT INTO deployments (migration_id, target_database_id, kind, executed_by) VALUES (%s, %s, "
                "'apply', %s)", (m["id"], tdb["id"], dba))
    assert not drift_job.check_one(hub, provider, rcfg)


def test_enfileira_os_bancos_sem_comparacao_recente(hub, tdb):  # noqa: F811
    assert drift_job.enqueue_due(hub, 0) == 0
    assert drift_job.enqueue_due(hub, 24) >= 1
    assert drift_job.enqueue_due(hub, 24) == 0
    q = hub.execute("SELECT count(*) AS n FROM drift_checks WHERE target_database_id = %s AND status = 'queued'",
                    (tdb["id"],)).fetchone()["n"]
    assert q == 1
    hub.execute("DELETE FROM drift_checks")


def test_escopo_sem_v0_nao_e_comparado(hub, provider, rcfg, tdb, monkeypatch):  # noqa: F811
    """Sem v0 o checker cai na baseline padrão de desenvolvimento: comparar daria drift falso."""
    from app.checker.run import DEFAULT_BASELINE, _local_source as local
    monkeypatch.setattr(drift_job, "choose_baseline", lambda *_: local(BASE_SQL, DEFAULT_BASELINE))
    hub.execute("INSERT INTO drift_checks (target_database_id) VALUES (%s)", (tdb["id"],))
    assert drift_job.check_one(hub, provider, rcfg)
    row = hub.execute("SELECT * FROM drift_checks WHERE target_database_id = %s ORDER BY id DESC LIMIT 1",
                      (tdb["id"],)).fetchone()
    assert (row["status"], row["color"], row["items"]) == ("skipped", None, [])
    assert "não tem v0" in row["reasons"][0]



def fixes(hub, tdb):  # noqa: F811
    return hub.execute("SELECT * FROM drift_fixes WHERE target_database_id = %s ORDER BY id", (tdb["id"],)).fetchall()


def approve(hub, fid):  # noqa: F811
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    hub.execute("UPDATE drift_fixes SET status = 'approved', decided_by = %s, decided_at = now() WHERE id = %s",
                (dba, fid))


def test_amarelo_abre_uma_correcao_so(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person ADD COLUMN phone varchar(20);")
    row = compare(hub, provider, rcfg, tdb)
    [f] = fixes(hub, tdb)
    assert (f["status"], f["drift_check_id"], f["script_sql"]) == ("awaiting_dba", row["id"], row["script_sql"])
    assert f["lint"] == []                                  # DROP COLUMN sem dados: sem aviso (irreversible fica de fora)
    compare(hub, provider, rcfg, tdb)                       # mesmo drift: não abre outra
    assert len(fixes(hub, tdb)) == 1

    run(tdb["target"], "CREATE INDEX ix_person_phone ON iam.feng_person (phone);")
    row = compare(hub, provider, rcfg, tdb)                 # drift mudou: troca a correção
    old, new = fixes(hub, tdb)
    assert (old["status"], new["status"], new["drift_check_id"]) == ("superseded", "awaiting_dba", row["id"])
    assert "o drift mudou" in old["reason"]

    run(tdb["target"], "DROP INDEX iam.ix_person_phone; ALTER TABLE iam.feng_person DROP COLUMN phone;")
    compare(hub, provider, rcfg, tdb)                       # voltou sozinho: a correção deixa de valer
    assert fixes(hub, tdb)[-1]["status"] == "superseded"


def test_drift_mantido_nao_abre_correcao(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person ADD COLUMN phone varchar(20);")
    check = compare(hub, provider, rcfg, tdb)
    rid = hub.execute("""INSERT INTO requests (requester_id, title, mode, scope, input, status, keeps_drift_target_id,
                                               keeps_drift_check_id)
                         SELECT id, 'mantém', 'sql', 'clientea', '{}', 'awaiting_dba', %s, %s FROM users
                         WHERE github_id = 1002 RETURNING id""", (tdb["id"], check["id"])).fetchone()["id"]
    try:
        compare(hub, provider, rcfg, tdb)
        [f] = fixes(hub, tdb)                               # a que esperava sai, e não abre outra
        assert f["status"] == "superseded" and f"#{rid}" in f["reason"]
    finally:
        hub.execute("DELETE FROM requests WHERE id = %s", (rid,))


def test_vermelho_nao_abre_correcao(hub, provider, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "DROP TABLE loy.feng_plan CASCADE;")
    assert compare(hub, provider, rcfg, tdb)["color"] == "red"
    assert fixes(hub, tdb) == []


def test_correcao_aprovada_roda_e_o_banco_volta_ao_esperado(hub, provider, cfg, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person ADD COLUMN phone varchar(20);"
                       "CREATE INDEX ix_person_birth ON iam.feng_person (birth_date);")
    compare(hub, provider, rcfg, tdb)
    [f] = fixes(hub, tdb)
    assert not drift_job.fix_one(hub, provider, rcfg)       # ainda sem aprovação
    approve(hub, f["id"])
    assert drift_job.fix_one(hub, provider, rcfg, cfg.timeout, cfg.lock_timeout)
    [f] = fixes(hub, tdb)
    assert f["status"] == "applied", f["log"]
    last = hub.execute("SELECT * FROM drift_checks WHERE target_database_id = %s ORDER BY id DESC LIMIT 1",
                       (tdb["id"],)).fetchone()
    assert (last["color"], last["requested_by"]) == ("ok", f["decided_by"])
    with psycopg.connect(host=tdb["target"].host, port=tdb["target"].port, dbname=tdb["target"].database,
                         user=tdb["target"].user, password=tdb["target"].password) as c:
        cols = c.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = 'iam' "
                         "AND table_name = 'feng_person' AND column_name = 'phone'").fetchall()
    assert cols == []


def test_correcao_aprovada_nao_roda_se_o_drift_mudou(hub, provider, cfg, rcfg, tdb):  # noqa: F811
    run(tdb["target"], "ALTER TABLE iam.feng_person ADD COLUMN phone varchar(20);")
    compare(hub, provider, rcfg, tdb)
    [f] = fixes(hub, tdb)
    approve(hub, f["id"])
    run(tdb["target"], "UPDATE iam.feng_person SET phone = '21999999999';")   # agora a volta perderia dados
    assert drift_job.fix_one(hub, provider, rcfg, cfg.timeout, cfg.lock_timeout)
    [f] = fixes(hub, tdb)
    assert f["status"] == "superseded" and "o drift mudou" in f["reason"]
    with psycopg.connect(host=tdb["target"].host, port=tdb["target"].port, dbname=tdb["target"].database,
                         user=tdb["target"].user, password=tdb["target"].password) as c:
        assert c.execute("SELECT count(*) FROM iam.feng_person WHERE phone IS NOT NULL").fetchone()[0] > 0



def test_lint_avisa_indice_sem_concurrently(hub, provider, rcfg, tdb):  # noqa: F811
    """Apagaram um índice no banco: a volta recria sem CONCURRENTLY, e o lint avisa que isso trava as escritas."""
    run(tdb["target"], "DROP INDEX iam.ix_person_lower_name;")
    assert compare(hub, provider, rcfg, tdb)["color"] == "yellow"
    [f] = fixes(hub, tdb)
    assert "require-concurrent-index-creation" in {x["rule"] for x in f["lint"]}, f["lint"]
