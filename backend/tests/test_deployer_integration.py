"""Deployer de ponta a ponta, com Liquibase e um Postgres de destino de verdade (o target-db, fictício).

Só roda dentro do container do deployer (precisa do binário `liquibase` e da rede `targets`):
    docker compose run --rm hub-deployer pytest tests/test_deployer_integration.py
Cada teste cria o próprio banco no target-db e apaga no fim.
"""
import json
import os
import shutil
import uuid
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg import sql as psql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.deployer import targets
from app.deployer.run import DeployerConfig, deploy_one, labels_for, recover_interrupted
from app.generation import generate
from app.git.local import LocalGitProvider
from app.runner.liquibase import Liquibase
from app.versions import CHANGELOG_PATH, changelog_yaml

pytestmark = pytest.mark.skipif(shutil.which("liquibase") is None or not os.environ.get("HUB_TARGET_CLIENTEA_DEV_PASSWORD"),
                                reason="só no container do deployer")



def admin_conn():
    """Superusuário do target-db fictício (o mesmo do clientea-dev), para criar e apagar o banco de cada teste."""
    a = targets.resolve("secret/clientea-dev")
    return psycopg.connect(host=a.host, port=a.port, dbname="postgres", user=a.user, password=a.password,
                           autocommit=True)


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
    return DeployerConfig(timeout=180)


def target_conn(t: targets.Target):
    return psycopg.connect(host=t.host, port=t.port, dbname=t.database, user=t.user, password=t.password,
                           autocommit=True, row_factory=dict_row)


@pytest.fixture()
def tdb(hub, monkeypatch):
    """Banco de destino novo (só com iam.member), registrado em target_databases com um secret próprio."""
    client = f"dt{uuid.uuid4().hex[:8]}"
    name = f"deploytest_{client}"
    with admin_conn() as admin:
        admin.execute(psql.SQL("CREATE DATABASE {}").format(psql.Identifier(name)))
    a = targets.resolve("secret/clientea-dev")
    prefix = targets.env_prefix(f"secret/{client}-dev")
    for k, v in (("HOST", a.host), ("PORT", str(a.port)), ("DATABASE", name), ("USER", a.user),
                 ("PASSWORD", a.password)):
        monkeypatch.setenv(prefix + k, v)
    t = targets.resolve(f"secret/{client}-dev")
    with target_conn(t) as c:
        c.execute("CREATE SCHEMA iam; CREATE TABLE iam.member (id bigint PRIMARY KEY, name text NOT NULL)")
    tid = hub.execute("INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'dev', %s) "
                      "RETURNING id", (client, f"secret/{client}-dev")).fetchone()["id"]
    info = {"id": tid, "client": client, "target": t, "migrations": []}
    yield info
    hub.execute("DELETE FROM deployments WHERE target_database_id = %s", (tid,))
    hub.execute("DELETE FROM target_databases WHERE id = %s", (tid,))
    if info["migrations"]:
        hub.execute("UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL "
                    "WHERE id = ANY(%s)", (info["migrations"],))
    with admin_conn() as admin:
        admin.execute(psql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(psql.Identifier(name)))


def version(hub, provider, tdb, sql_text, rollback="SELECT 1;", scope="core", title="Versao de teste"):
    """Versão mergeada de verdade: arquivo gerado pelo hub, publicado no Git e com número da sequência."""
    dev = hub.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    inp = {"sql": sql_text, "rollback_sql": rollback}
    rid = hub.execute("""INSERT INTO requests (requester_id, title, mode, scope, input, status)
                         VALUES (%s, %s, 'sql', %s, %s, 'merged') RETURNING id""",
                      (dev, title, scope, Jsonb(inp))).fetchone()["id"]
    f = generate(request_id=rid, title=title, mode="sql", scope=scope, input=inp, author="dev-ana")
    pub = provider.publish(branch=f"migration/{rid}", file_path=f.file_path, content=f.content, message=title,
                           author_name="Ana", author_email="1001+dev-ana@users.noreply.github.com")
    m = hub.execute("""INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha,
                                               version_number, merged_at, merge_commit_sha)
                       VALUES (%s, %s, %s, %s, %s, %s, nextval('migration_version_seq'), now(), %s)
                       RETURNING id, version_number, file_path, changeset_id""",
                    (rid, f.changeset_id, f.file_path, scope, pub.pr_url, pub.commit_sha, pub.commit_sha)).fetchone()
    tdb["migrations"].append(m["id"])
    m["content"] = f.content
    return m


def queue(hub, tdb, *migrations):
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    return [hub.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by)
                           VALUES (%s, %s, 'apply', %s) RETURNING id""", (m["id"], tdb["id"], dba)).fetchone()["id"]
            for m in migrations]


def dep(hub, i):
    return hub.execute("SELECT * FROM deployments WHERE id = %s", (i,)).fetchone()


def applied_versions(hub, tdb):
    return [r["version_number"] for r in hub.execute(
        "SELECT version_number FROM applied_migrations WHERE target_database_id = %s ORDER BY 1", (tdb["id"],))]


def lb(t, timeout=180):
    return Liquibase(host=t.host, port=t.port, user=t.user, password=t.password, timeout=timeout)


def test_aplica_em_ordem_e_o_changelog_da_main_reconhece(hub, provider, cfg, tdb, tmp_path):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_a (id int);", "DROP TABLE iam.deploy_a;")
    v2 = version(hub, provider, tdb, "ALTER TABLE iam.deploy_a ADD COLUMN nome text;",
                 "ALTER TABLE iam.deploy_a DROP COLUMN nome;")
    d1, d2 = queue(hub, tdb, v1, v2)

    assert deploy_one(hub, provider, cfg)                 # sem filtro: pega a menor versão do banco
    assert (dep(hub, d1)["status"], dep(hub, d2)["status"]) == ("succeeded", "queued"), dep(hub, d1)["log"]
    assert deploy_one(hub, provider, cfg)
    r1, r2 = dep(hub, d1), dep(hub, d2)
    assert r2["status"] == "succeeded", r2["log"]
    assert r1["liquibase_deployment_id"] and r2["liquibase_deployment_id"]
    assert r1["started_at"] and r1["finished_at"]
    assert applied_versions(hub, tdb) == [v1["version_number"], v2["version_number"]]
    assert not deploy_one(hub, provider, cfg, only_deployment_id=d1)  # nada mais na fila

    with target_conn(tdb["target"]) as c:
        cols = [r["column_name"] for r in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'iam' AND table_name = 'deploy_a' "
            "ORDER BY ordinal_position")]
        assert cols == ["id", "nome"]
        rows = c.execute("SELECT id, filename, labels FROM public.databasechangelog ORDER BY orderexecuted").fetchall()
    assert [(r["id"], r["filename"]) for r in rows] == [(v1["changeset_id"], v1["file_path"]), (v2["changeset_id"], v2["file_path"])]

    # O changelog.yaml da main, rodado sem o hub, não vê nada pendente: o caminho gravado é o mesmo.
    work = tmp_path / "main"
    for m in (v1, v2):
        (work / m["file_path"]).parent.mkdir(parents=True, exist_ok=True)
        (work / m["file_path"]).write_text(m["content"] + "\n")
    (work / CHANGELOG_PATH).write_text(changelog_yaml([(m["version_number"], 0, m["file_path"]) for m in (v1, v2)]))
    out = lb(tdb["target"]).run(tdb["target"].database, work, CHANGELOG_PATH, ["update-sql"],
                                label_filter=labels_for(tdb["client"]))
    assert out.ok, out.output
    assert "-- Changeset" not in out.output, out.output

    for r in (r1, r2):
        assert tdb["target"].password not in (r["log"] or "")


def test_versao_ja_aplicada_fora_do_hub(hub, provider, cfg, tdb, tmp_path):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_fora (id int);", "DROP TABLE iam.deploy_fora;")
    work = tmp_path / "fora"
    (work / v1["file_path"]).parent.mkdir(parents=True)
    (work / v1["file_path"]).write_text(v1["content"] + "\n")
    (work / "m.json").write_text(json.dumps({"databaseChangeLog": [{"include": {"file": v1["file_path"]}}]}))
    out = lb(tdb["target"]).run(tdb["target"].database, work, "m.json", ["update"], label_filter=labels_for(tdb["client"]))
    assert out.ok, out.output
    [d1] = queue(hub, tdb, v1)

    assert deploy_one(hub, provider, cfg, only_deployment_id=d1)
    r = dep(hub, d1)
    assert r["status"] == "succeeded"
    assert "já estava aplicada neste banco" in r["log"] and "liquibase update" not in r["log"]
    with target_conn(tdb["target"]) as c:
        assert r["liquibase_deployment_id"] == c.execute("SELECT deployment_id FROM public.databasechangelog").fetchone()["deployment_id"]
    assert applied_versions(hub, tdb) == [v1["version_number"]]


def test_falha_para_e_cancela_as_seguintes(hub, provider, cfg, tdb):
    v1 = version(hub, provider, tdb, "ALTER TABLE iam.nao_existe ADD COLUMN x int;")
    v2 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_depois (id int);", "DROP TABLE iam.deploy_depois;")
    d1, d2 = queue(hub, tdb, v1, v2)

    assert deploy_one(hub, provider, cfg)
    r1, r2 = dep(hub, d1), dep(hub, d2)
    assert r1["status"] == "failed" and "nao_existe" in r1["log"]
    assert r2["status"] == "canceled" and r2["finished_at"] is not None
    assert r2["log"] == f"Não rodou: a versão {v1['version_number']} falhou antes (deploy #{d1})."
    assert not deploy_one(hub, provider, cfg, only_deployment_id=d2)
    assert applied_versions(hub, tdb) == []
    with target_conn(tdb["target"]) as c:
        assert c.execute("SELECT to_regclass('iam.deploy_depois') AS t").fetchone()["t"] is None


def test_timeout(hub, provider, cfg, tdb):
    v1 = version(hub, provider, tdb, "SELECT pg_sleep(30);")
    [d1] = queue(hub, tdb, v1)
    assert deploy_one(hub, provider, replace(cfg, timeout=1), only_deployment_id=d1)
    r = dep(hub, d1)
    assert r["status"] == "failed"
    assert "TIMEOUT depois de 1s" in r["log"] and "HUB_DEPLOY_TIMEOUT" in r["log"] and "release-locks" in r["log"]


def test_label_de_outro_cliente_nao_e_aplicado(hub, provider, cfg, tdb):
    # A API não deixa chegar aqui (a versão não vale para o banco); o deployer confere de novo.
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_outro (id int);", scope="client:outro")
    [d1] = queue(hub, tdb, v1)
    assert deploy_one(hub, provider, cfg, only_deployment_id=d1)
    r = dep(hub, d1)
    assert r["status"] == "failed" and "não está na databasechangelog" in r["log"], r["log"]


def test_secret_faltando(hub, provider, cfg, tdb, monkeypatch):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_s (id int);")
    [d1] = queue(hub, tdb, v1)
    prefix = targets.env_prefix(f"secret/{tdb['client']}-dev")
    monkeypatch.delenv(prefix + "PASSWORD")
    assert deploy_one(hub, provider, cfg, only_deployment_id=d1)
    r = dep(hub, d1)
    assert r["status"] == "failed"
    assert f"faltam {prefix}PASSWORD" in r["log"] and tdb["target"].password not in r["log"]


def test_recupera_deploy_interrompido(hub, provider, cfg, tdb):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_r (id int);")
    v2 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_r2 (id int);")
    d1, d2 = queue(hub, tdb, v1, v2)
    hub.execute("UPDATE deployments SET status = 'running', started_at = now() WHERE id = %s", (d1,))

    assert not deploy_one(hub, provider, cfg, only_deployment_id=d2)   # um rodando no banco: o próximo espera
    assert recover_interrupted(hub) >= 1
    r1, r2 = dep(hub, d1), dep(hub, d2)
    assert r1["status"] == "failed" and "parou no meio" in r1["log"]
    assert r2["status"] == "canceled" and f"#{d1} foi interrompido" in r2["log"]
