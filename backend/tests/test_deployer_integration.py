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


def version(hub, provider, tdb, sql_text, rollback="SELECT 1;", scope="whitelabel", title="Versao de teste"):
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


def test_lock_timeout_cancela_rapido_e_nada_fica_aplicado(hub, provider, cfg, tdb):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_lock (id int);", "DROP TABLE iam.deploy_lock;")
    v2 = version(hub, provider, tdb, "ALTER TABLE iam.deploy_lock ADD COLUMN nome text;",
                 "ALTER TABLE iam.deploy_lock DROP COLUMN nome;")
    d1, d2 = queue(hub, tdb, v1, v2)
    assert deploy_one(hub, provider, cfg, only_deployment_id=d1) and dep(hub, d1)["status"] == "succeeded"

    # Outra sessão segura a tabela (como uma transação longa do app em produção).
    with target_conn(tdb["target"]) as holder:
        holder.autocommit = False
        holder.execute("LOCK TABLE iam.deploy_lock IN ACCESS SHARE MODE")
        assert deploy_one(hub, provider, replace(cfg, lock_timeout="1s"), only_deployment_id=d2)
        holder.rollback()
    r = dep(hub, d2)
    assert r["status"] == "failed", r["log"]
    assert "lock timeout" in r["log"] and "HUB_DEPLOY_LOCK_TIMEOUT" in r["log"]
    assert (r["finished_at"] - r["started_at"]).total_seconds() < 60   # não esperou o HUB_DEPLOY_TIMEOUT (180 s)
    assert applied_versions(hub, tdb) == [v1["version_number"]]
    with target_conn(tdb["target"]) as c:
        cols = [x["column_name"] for x in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'iam' AND table_name = 'deploy_lock'")]
    assert cols == ["id"]


def test_label_de_outro_cliente_nao_e_aplicado(hub, provider, cfg, tdb):
    # A API não deixa chegar aqui (a versão não vale para o banco); o deployer confere de novo.
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.deploy_outro (id int);", scope="outro")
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


# --- rollback (Backend 4d) ---------------------------------------------------

def queue_rollback(hub, tdb, *migrations):
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    return [hub.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by)
                           VALUES (%s, %s, 'rollback', %s) RETURNING id""", (m["id"], tdb["id"], dba)).fetchone()["id"]
            for m in migrations]


def run_all(hub, provider, cfg, ids):
    for i in ids:
        assert deploy_one(hub, provider, cfg, only_deployment_id=i)
    return [dep(hub, i) for i in ids]


def changelog_ids(tdb):
    with target_conn(tdb["target"]) as c:
        return [r["id"] for r in c.execute("SELECT id FROM public.databasechangelog ORDER BY orderexecuted")]


def test_rollback_volta_ate_n_e_reaplica(hub, provider, cfg, tdb, tmp_path):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.rb_a (id int);", "DROP TABLE iam.rb_a;")
    v2 = version(hub, provider, tdb, "ALTER TABLE iam.rb_a ADD COLUMN nome text;", "ALTER TABLE iam.rb_a DROP COLUMN nome;")
    v3 = version(hub, provider, tdb, "CREATE TABLE iam.rb_b (id int);", "DROP TABLE iam.rb_b;")
    applies = run_all(hub, provider, cfg, queue(hub, tdb, v1, v2, v3))
    assert [a["status"] for a in applies] == ["succeeded"] * 3

    r3, r2 = run_all(hub, provider, cfg, queue_rollback(hub, tdb, v3, v2))
    assert (r3["status"], r2["status"]) == ("succeeded", "succeeded"), (r3["log"], r2["log"])
    assert "liquibase rollback-count --count=1" in r3["log"]
    assert "Rollback de emergência" in r3["log"] and "próximo deploy a aplica de novo" in r3["log"]
    assert r3["liquibase_deployment_id"] == applies[2]["liquibase_deployment_id"]   # o do deploy desfeito
    assert applied_versions(hub, tdb) == [v1["version_number"]]
    assert changelog_ids(tdb) == [v1["changeset_id"]]
    with target_conn(tdb["target"]) as c:
        assert c.execute("SELECT to_regclass('iam.rb_b') AS t").fetchone()["t"] is None
        cols = [r["column_name"] for r in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'iam' AND table_name = 'rb_a'")]
        assert cols == ["id"]

    # O changelog.yaml da main, sem o hub, vê como pendentes exatamente as versões desfeitas.
    work = tmp_path / "main"
    for m in (v1, v2, v3):
        (work / m["file_path"]).parent.mkdir(parents=True, exist_ok=True)
        (work / m["file_path"]).write_text(m["content"] + "\n")
    (work / CHANGELOG_PATH).write_text(changelog_yaml([(m["version_number"], 0, m["file_path"]) for m in (v1, v2, v3)]))
    out = lb(tdb["target"]).run(tdb["target"].database, work, CHANGELOG_PATH, ["update-sql"],
                                label_filter=labels_for(tdb["client"]))
    assert out.ok, out.output
    pending = [m for m in (v1, v2, v3) if f"{m['file_path']}::{m['changeset_id']}::" in out.output]
    assert pending == [v2, v3], out.output

    [again] = run_all(hub, provider, cfg, queue(hub, tdb, v2))           # reaplicar depois do rollback
    assert again["status"] == "succeeded", again["log"]
    assert applied_versions(hub, tdb) == [v1["version_number"], v2["version_number"]]


def test_rollback_de_versao_ja_desfeita_fora_do_hub(hub, provider, cfg, tdb, tmp_path):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.rb_fora (id int);", "DROP TABLE iam.rb_fora;")
    run_all(hub, provider, cfg, queue(hub, tdb, v1))
    work = tmp_path / "fora"
    (work / v1["file_path"]).parent.mkdir(parents=True)
    (work / v1["file_path"]).write_text(v1["content"] + "\n")
    (work / "m.json").write_text(json.dumps({"databaseChangeLog": [{"include": {"file": v1["file_path"]}}]}))
    out = lb(tdb["target"]).run(tdb["target"].database, work, "m.json", ["rollback-count", "--count=1"],
                                label_filter=labels_for(tdb["client"]))
    assert out.ok, out.output

    [r] = run_all(hub, provider, cfg, queue_rollback(hub, tdb, v1))
    assert r["status"] == "succeeded"
    assert "já tinha sido desfeita fora do hub" in r["log"] and "rollback-count" not in r["log"]
    assert applied_versions(hub, tdb) == []


def test_rollback_que_falha_cancela_os_seguintes(hub, provider, cfg, tdb):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.rb_f (id int);", "DROP TABLE iam.rb_f;")
    v2 = version(hub, provider, tdb, "CREATE TABLE iam.rb_g (id int);", "DROP TABLE iam.nao_existe;")
    run_all(hub, provider, cfg, queue(hub, tdb, v1, v2))
    r2, r1 = queue_rollback(hub, tdb, v2, v1)

    assert deploy_one(hub, provider, cfg)
    a, b = dep(hub, r2), dep(hub, r1)
    assert a["status"] == "failed" and "nao_existe" in a["log"]
    assert b["status"] == "canceled" and b["log"] == f"Não rodou: o rollback da versão {v2['version_number']} falhou antes (deploy #{r2})."
    assert applied_versions(hub, tdb) == [v1["version_number"], v2["version_number"]]
    assert changelog_ids(tdb) == [v1["changeset_id"], v2["changeset_id"]]


def test_rollback_de_versao_irreversivel_avisa_no_log(hub, provider, cfg, tdb):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.rb_i (id int);", "DROP TABLE iam.rb_i;")
    hub.execute("INSERT INTO check_runs (migration_id, status, result, started_at, finished_at) VALUES (%s, 'succeeded', %s, now(), now())",
                (v1["id"], Jsonb({"steps": [], "warnings": [{"rule": "irreversible", "level": "warning",
                                                               "statement": "DROP ...", "message": "irreversível"}]})))
    run_all(hub, provider, cfg, queue(hub, tdb, v1))
    [r] = run_all(hub, provider, cfg, queue_rollback(hub, tdb, v1))
    assert r["status"] == "succeeded", r["log"]                         # não bloqueia
    assert "recria a estrutura, mas não os dados" in r["log"]


# --- bancos de destino locais: trava host:porta ------------------------------

def test_banco_fora_de_HUB_TARGET_ALLOWED_nao_e_tocado(hub, provider, cfg, tdb, monkeypatch):
    v1 = version(hub, provider, tdb, "CREATE TABLE iam.trava (id int);", "DROP TABLE iam.trava;")
    [d1] = queue(hub, tdb, v1)
    with monkeypatch.context() as m:                       # só durante o deploy (o teardown do tdb usa o target-db)
        m.setenv("HUB_TARGET_ALLOWED", "host.docker.internal:5434")
        assert deploy_one(hub, provider, cfg, only_deployment_id=d1)
    r = dep(hub, d1)
    assert r["status"] == "failed"
    assert "não está em HUB_TARGET_ALLOWED" in r["log"] and "liquibase" not in r["log"].lower()
    assert tdb["target"].password not in r["log"]
    assert changelog_ids_or_none(tdb) is None


def changelog_ids_or_none(tdb):
    with target_conn(tdb["target"]) as c:
        if c.execute("SELECT to_regclass('public.databasechangelog') AS t").fetchone()["t"] is None:
            return None
        return changelog_ids(tdb)


# --- v0 dos bancos cadastrados -------------------------------------------------

@pytest.fixture()
def cadastrado(hub):
    """Um banco cadastrado como pela tela (conexão e senha cifrada no banco do hub), apontando para o clientea_dev."""
    from app import secrets
    a = targets.resolve("secret/clientea-dev")
    client = f"v0{uuid.uuid4().hex[:6]}"
    tid = hub.execute(
        """INSERT INTO target_databases (client, environment, host, port, dbname, username, password_enc,
                                         baseline_status, baseline_requested_at)
           VALUES (%s, 'dev', %s, %s, %s, %s, %s, 'pending', now()) RETURNING id""",
        (client, a.host, a.port, a.database, a.user, secrets.encrypt(a.password))).fetchone()["id"]
    yield {"id": tid, "client": client, "scope": client, "password": a.password}
    hub.execute("DELETE FROM baselines WHERE scope = %s", (client,))
    hub.execute("DELETE FROM scope_schema WHERE scope = %s", (client,))
    hub.execute("DELETE FROM target_databases WHERE id = %s", (tid,))


def capture_and_register(hub, provider, tid):
    """O deployer tira o schema (captured); o worker registra a v0 no repositório de changelogs (ok)."""
    from app.baselines import register_captured
    from app.deployer.baseline import capture_one
    assert capture_one(hub, provider, only_target_id=tid)
    t = hub.execute("SELECT baseline_status, baseline_error FROM target_databases WHERE id = %s", (tid,)).fetchone()
    assert t["baseline_status"] == "captured", t["baseline_error"]
    assert register_captured(hub, provider, only_target_id=tid)


def test_v0_e_tirada_do_banco_uma_vez_e_fica_fixa(hub, provider, cadastrado):
    from app.deployer.baseline import capture_one
    capture_and_register(hub, provider, cadastrado["id"])
    t = hub.execute("SELECT * FROM target_databases WHERE id = %s", (cadastrado["id"],)).fetchone()
    assert (t["baseline_status"], t["baseline_error"], t["baseline_requested_at"], t["baseline_sql"]) == (
        "ok", None, None, None), t["baseline_error"]
    [b] = hub.execute("SELECT * FROM baselines WHERE scope = %s", (cadastrado["scope"],)).fetchall()
    assert b["source"] == f"{cadastrado['client']}/dev"
    content = provider.read_file(b["commit_sha"], f"baselines/{cadastrado['client']}.sql")
    assert "CREATE TABLE iam.member" in content and "restrict" not in content
    assert not capture_one(hub, provider, only_target_id=cadastrado["id"])        # nada pedido
    # pedido de novo por fora da API: o worker recusa, a v0 continua a mesma
    hub.execute("UPDATE target_databases SET baseline_status = 'pending', baseline_requested_at = now() WHERE id = %s",
                (cadastrado["id"],))
    from app.baselines import register_captured
    assert capture_one(hub, provider, only_target_id=cadastrado["id"])
    assert register_captured(hub, provider, only_target_id=cadastrado["id"])
    t = hub.execute("SELECT baseline_status, baseline_error FROM target_databases WHERE id = %s", (cadastrado["id"],)).fetchone()
    assert t["baseline_status"] == "error" and "fixa" in t["baseline_error"]
    assert len(hub.execute("SELECT 1 FROM baselines WHERE scope = %s", (cadastrado["scope"],)).fetchall()) == 1


def test_v0_com_senha_errada_fica_com_o_erro_sem_a_senha(hub, provider, cadastrado):
    from app import secrets
    from app.deployer.baseline import capture_one
    hub.execute("UPDATE target_databases SET password_enc = %s WHERE id = %s",
                (secrets.encrypt("senha-errada-123"), cadastrado["id"]))
    assert capture_one(hub, provider, only_target_id=cadastrado["id"])
    t = hub.execute("SELECT baseline_status, baseline_error FROM target_databases WHERE id = %s",
                    (cadastrado["id"],)).fetchone()
    assert t["baseline_status"] == "error" and "pg_dump falhou" in t["baseline_error"]
    assert "senha-errada-123" not in t["baseline_error"]
    assert hub.execute("SELECT 1 FROM baselines WHERE scope = %s", (cadastrado["scope"],)).fetchone() is None


def test_banco_cadastrado_fora_da_trava_nao_conecta(hub, provider, cadastrado, monkeypatch):
    from app.deployer.baseline import capture_one
    monkeypatch.setenv("HUB_TARGET_ALLOWED", "outro-host:5432")
    assert capture_one(hub, provider, only_target_id=cadastrado["id"])
    t = hub.execute("SELECT baseline_status, baseline_error FROM target_databases WHERE id = %s",
                    (cadastrado["id"],)).fetchone()
    assert t["baseline_status"] == "error" and "HUB_TARGET_ALLOWED" in t["baseline_error"]
