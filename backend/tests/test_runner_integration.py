"""Runner de ponta a ponta, com Liquibase e o Postgres dos checks de verdade.

Só roda dentro do container do runner (precisa do binário `liquibase`, do pg_dump e do check-db):
    docker compose run --rm hub-runner pytest tests/test_runner_integration.py
"""
import os
import shutil
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.git.local import LocalGitProvider
from app.runner.run import RunnerConfig, run_check_one
from app.worker import publish_one

pytestmark = pytest.mark.skipif(shutil.which("liquibase") is None or not os.environ.get("HUB_CHECK_DB_PASSWORD"),
                                reason="só no container do runner")


@pytest.fixture()
def hub():
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options="-c search_path=hub") as c:
        yield c


@pytest.fixture()
def provider(tmp_path):
    return LocalGitProvider(tmp_path / "changelogs.git")


@pytest.fixture()
def cfg():
    return RunnerConfig.from_env()


def checked(hub, provider, cfg, *, mode, inp, scope="core", title="Migration de teste"):
    """Cria a requisição, publica no Git (worker) e roda o check. Devolve (requisição, check_run, decisões)."""
    dev = hub.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    rid = hub.execute("""INSERT INTO requests (requester_id, title, mode, scope, input)
                         VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                      (dev, title, mode, scope, Jsonb(inp))).fetchone()["id"]
    assert publish_one(hub, provider, only_request_id=rid)
    cr = hub.execute("""SELECT cr.id FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
                        WHERE m.request_id = %s""", (rid,)).fetchone()["id"]
    assert run_check_one(hub, provider, cfg, only_check_run_id=cr)
    req = hub.execute("SELECT * FROM requests WHERE id = %s", (rid,)).fetchone()
    run = hub.execute("SELECT * FROM check_runs WHERE id = %s", (cr,)).fetchone()
    decisions = hub.execute("SELECT * FROM decisions WHERE check_run_id = %s", (cr,)).fetchall()
    return req, run, decisions


def steps(run):
    return {s["name"]: s["status"] for s in run["result"]["steps"]}


def add_column(table="iam.member", name="email", data_type="varchar(255)", **extra):
    return {"operations": [{"type": "add_column", "table": table, "column": {"name": name, "data_type": data_type, **extra}}]}


def test_migration_boa_vai_para_o_dba(hub, provider, cfg):
    req, run, decisions = checked(hub, provider, cfg, mode="guided", inp=add_column())
    assert run["status"] == "succeeded", run["result"]
    assert steps(run) == {"preparar": "passed", "dry-run": "passed", "lint": "passed", "aplicar": "passed",
                          "desfazer": "passed", "reaplicar": "passed"}
    assert "ALTER TABLE iam.member ADD email VARCHAR(255)" in run["result"]["generated_sql"]
    assert "+    email character varying(255)" in run["result"]["schema_diff"]
    assert req["status"] == "awaiting_dba"
    assert decisions == []
    # o banco de teste foi apagado
    with cfg.admin_conn() as admin:
        assert admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (f"run_{run['id']}",)).fetchone() is None


def test_not_null_sem_default_e_reprovado_pelo_lint(hub, provider, cfg):
    req, run, decisions = checked(hub, provider, cfg, mode="guided", inp=add_column(nullable=False))
    assert run["status"] == "failed"
    s = steps(run)
    assert s["lint"] == "failed"
    assert s["aplicar"] == "passed"            # no banco vazio aplicaria; quem pega é o lint
    assert req["status"] == "rejected"
    [d] = decisions
    assert (d["decision"], d["origin"]) == ("rejected", "automatic")
    assert "NOT NULL sem DEFAULT" in d["reason"]


def test_sql_invalido_falha_no_aplicar_e_pula_o_resto(hub, provider, cfg):
    req, run, decisions = checked(hub, provider, cfg, mode="sql",
                                  inp={"sql": "ALTER TABLE iam.nao_existe ADD x int;",
                                       "rollback_sql": "ALTER TABLE iam.nao_existe DROP COLUMN x;"})
    s = steps(run)
    assert (s["aplicar"], s["desfazer"], s["reaplicar"]) == ("failed", "skipped", "skipped")
    assert run["status"] == "failed" and req["status"] == "rejected" and len(decisions) == 1


def test_rollback_que_nao_desfaz_e_reprovado(hub, provider, cfg):
    req, run, _ = checked(hub, provider, cfg, mode="sql",
                          inp={"sql": "CREATE TABLE iam.extra (id int);", "rollback_sql": "SELECT 1;"})
    s = steps(run)
    assert (s["aplicar"], s["desfazer"], s["reaplicar"]) == ("passed", "failed", "skipped")
    detail = next(x["detail"] for x in run["result"]["steps"] if x["name"] == "desfazer")
    assert "não voltou o schema" in detail and "iam.extra" in detail
    assert req["status"] == "rejected"


def test_drop_column_passa_com_aviso(hub, provider, cfg):
    # member_id é a coluna do meio: o rollback a recria no fim, e isso não pode reprovar
    req, run, _ = checked(hub, provider, cfg, mode="sql", inp={
        "sql": "ALTER TABLE iam.member_login DROP COLUMN member_id;",
        "rollback_sql": "ALTER TABLE iam.member_login ADD COLUMN member_id bigint NOT NULL "
                        "REFERENCES iam.member (id);"})
    assert run["status"] == "succeeded", run["result"]
    assert [w["rule"] for w in run["result"]["warnings"]] == ["irreversible"]
    assert req["status"] == "awaiting_dba"


def test_concurrently_funciona(hub, provider, cfg):
    _, run, _ = checked(hub, provider, cfg, mode="sql", inp={
        "sql": "CREATE INDEX CONCURRENTLY ix_member_name ON iam.member (name);",
        "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_name;"})
    assert run["status"] == "succeeded", run["result"]


def test_escopo_de_cliente(hub, provider, cfg):
    _, run, _ = checked(hub, provider, cfg, mode="guided", scope="client:clientea",
                        inp=add_column(name="apelido", data_type="text"))
    assert run["status"] == "succeeded", run["result"]
    assert "--label-filter=core or client-clientea" in run["log"]


def test_baseline_ausente_e_error_sem_decisao(hub, provider, cfg):
    bad = replace(cfg, baseline_path=Path("/nao/existe.dump"))
    req, run, decisions = checked(hub, provider, bad, mode="guided", inp=add_column(name="z", data_type="text"))
    assert run["status"] == "error"
    assert "baseline não encontrada" in run["result"]["error"]
    assert decisions == []
    assert req["status"] == "checking"           # ninguém é reprovado por problema do hub


def test_commit_antigo_nao_muda_a_requisicao(hub, provider, cfg):
    req, run, _ = checked(hub, provider, cfg, mode="guided", inp=add_column(name="w", data_type="text"))
    assert req["status"] == "awaiting_dba"
    # chega um commit mais novo (correção) e o check do commit antigo roda de novo
    hub.execute("""INSERT INTO migrations (request_id, changeset_id, file_path, scope, commit_sha)
                   VALUES (%s, 'cs', 'f.yaml', 'core', %s)""", (req["id"], "f" * 40))
    old = hub.execute("INSERT INTO check_runs (migration_id) VALUES (%s) RETURNING id", (run["migration_id"],)).fetchone()["id"]
    hub.execute("UPDATE requests SET status = 'checking' WHERE id = %s", (req["id"],))
    assert run_check_one(hub, provider, cfg, only_check_run_id=old)
    assert hub.execute("SELECT status FROM requests WHERE id = %s", (req["id"],)).fetchone()["status"] == "checking"


def test_fila_vazia(hub, provider, cfg):
    assert run_check_one(hub, provider, cfg, only_check_run_id=-1) is False
