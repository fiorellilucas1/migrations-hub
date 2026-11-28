"""Deployer: pega um `deployment` em `queued` e aplica a versão no banco de destino com o Liquibase.

Fluxo de um deployment (uma versão num banco):
1. confere a `databasechangelog` do banco: se o changeset já está lá, a versão já foi aplicada (fora do hub
   ou num deploy interrompido). Fica `succeeded`, com isso no log, e o Liquibase não roda;
2. monta um changelog só com o arquivo da versão (lido do commit de merge) e roda `liquibase update`
   com o filtro de label do cliente (`core or client-<client>`);
3. confere de novo a `databasechangelog`: o changeset tem que estar lá. Grava o DEPLOYMENT_ID dele.

Falhou: o deployment fica `failed` e os seguintes do mesmo banco, ainda na fila, ficam `canceled`.
Um deploy por banco de cada vez: o próximo de um banco só sai quando nenhum outro está rodando nele,
e o deployer segura um advisory lock do banco enquanto aplica.

A senha do banco vai só por variável de ambiente para o Liquibase e é trocada por *** no log.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from ..git import GitProvider
from ..runner.liquibase import Liquibase
from . import targets

log = logging.getLogger("hub.deployer")

LOG_LIMIT = 100_000
LOCK = "SELECT pg_try_advisory_lock(hashtext('hub-deploy'), %s::int) AS ok"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('hub-deploy'), %s::int)"
HINT_LOCK = ("Se o Liquibase foi interrompido, o banco pode ter ficado com a databasechangeloglock presa: "
             "confira que nada está rodando nele e libere com `liquibase release-locks`.")


@dataclass(frozen=True)
class DeployerConfig:
    timeout: int = 300

    @classmethod
    def from_env(cls) -> "DeployerConfig":
        return cls(timeout=int(os.environ.get("HUB_DEPLOY_TIMEOUT", "300")))


@dataclass
class Result:
    ok: bool = False
    liquibase_deployment_id: str | None = None
    log: list[str] = field(default_factory=list)


def redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


def labels_for(client: str) -> str:
    return f"core or client-{client}"


def changelog_row(target: targets.Target, changeset_id: str, file_path: str) -> dict[str, Any] | None:
    """A linha do changeset na databasechangelog do banco, ou None se ele não foi aplicado."""
    with psycopg.connect(host=target.host, port=target.port, dbname=target.database, user=target.user,
                         password=target.password, connect_timeout=10, row_factory=dict_row) as conn:
        if conn.execute("SELECT to_regclass('public.databasechangelog') AS t").fetchone()["t"] is None:
            return None
        return conn.execute(
            """SELECT deployment_id, dateexecuted FROM public.databasechangelog
               WHERE id = %s AND filename = %s ORDER BY orderexecuted DESC LIMIT 1""",
            (changeset_id, file_path)).fetchone()


def apply(cfg: DeployerConfig, provider: GitProvider, job: dict[str, Any], out: Result) -> None:
    """Aplica uma versão. Preenche `out`; exceções sobem para quem chamou (viram `failed`)."""
    target = targets.resolve(job["connection_ref"])
    labels = labels_for(job["client"])
    out.log.append(f"deploy #{job['id']}: versão {job['version_number']} ({job['file_path']}, changeset "
                   f"{job['changeset_id']}) em {job['client']}/{job['environment']} "
                   f"(banco {target.database} em {target.host}:{target.port})")

    row = changelog_row(target, job["changeset_id"], job["file_path"])
    if row is not None:
        out.ok, out.liquibase_deployment_id = True, row["deployment_id"]
        out.log.append(f"A versão já estava aplicada neste banco (databasechangelog, {row['dateexecuted']}), "
                       "fora do hub ou num deploy interrompido. O Liquibase não rodou.")
        return

    content = provider.read_file(job["merge_commit_sha"], job["file_path"])
    with tempfile.TemporaryDirectory(prefix=f"deploy_{job['id']}_") as tmp:
        workdir = Path(tmp)
        (workdir / job["file_path"]).parent.mkdir(parents=True, exist_ok=True)
        (workdir / job["file_path"]).write_text(content + "\n")
        (workdir / "master.json").write_text(json.dumps({"databaseChangeLog": [{"include": {"file": job["file_path"]}}]}))
        lb = Liquibase(host=target.host, port=target.port, user=target.user, password=target.password,
                       timeout=cfg.timeout)
        r = lb.run(target.database, workdir, "master.json", ["update"], label_filter=labels)
    out.log.append(f"### liquibase update --label-filter=\"{labels}\" (exit {r.exit_code}, {r.seconds}s)\n{r.output}")
    if not r.ok:
        if r.exit_code == -1:
            out.log.append(f"O update passou de {cfg.timeout}s (HUB_DEPLOY_TIMEOUT) e foi interrompido. {HINT_LOCK}")
        return

    row = changelog_row(target, job["changeset_id"], job["file_path"])
    if row is None:
        out.log.append(f"O Liquibase terminou sem erro, mas o changeset não está na databasechangelog do banco. "
                       f"Confira o label do arquivo (escopo {job['scope']}) e o filtro ({labels}).")
        return
    out.ok, out.liquibase_deployment_id = True, row["deployment_id"]


# --- fila e registro -------------------------------------------------------

PICK = """
    SELECT d.id, d.target_database_id, m.id AS migration_id, m.version_number, m.file_path, m.changeset_id,
           m.scope, m.merge_commit_sha, t.client, t.environment, t.connection_ref
    FROM deployments d
    JOIN migrations m ON m.id = d.migration_id
    JOIN target_databases t ON t.id = d.target_database_id
    WHERE d.status = 'queued' AND d.kind = 'apply' {only}
      AND d.id = (SELECT min(q.id) FROM deployments q
                  WHERE q.target_database_id = d.target_database_id AND q.status = 'queued')
      AND NOT EXISTS (SELECT 1 FROM deployments r
                      WHERE r.target_database_id = d.target_database_id AND r.status = 'running')
    ORDER BY d.id
    LIMIT 1
    FOR UPDATE OF d SKIP LOCKED
"""


def _cancel_rest(hub: Connection, target_database_id: int, reason: str) -> None:
    hub.execute("""UPDATE deployments SET status = 'canceled', finished_at = now(), log = %s
                   WHERE target_database_id = %s AND status = 'queued'""", (reason, target_database_id))


def deploy_one(hub: Connection, provider: GitProvider, cfg: DeployerConfig,
               only_deployment_id: int | None = None) -> bool:
    """Roda o próximo deployment da fila. Devolve False se não havia nada para rodar. `hub` em autocommit."""
    with hub.transaction():
        only = "AND d.id = %s" if only_deployment_id is not None else ""
        job = hub.execute(PICK.format(only=only), (only_deployment_id,) if only else ()).fetchone()
        if job is None:
            return False
        if not hub.execute(LOCK, (job["target_database_id"],)).fetchone()["ok"]:
            return False  # outro deployer está neste banco
        hub.execute("UPDATE deployments SET status = 'running', started_at = now() WHERE id = %s", (job["id"],))

    log.info("deploy %s: versão %s no banco %s", job["id"], job["version_number"], job["target_database_id"])
    out = Result()
    secrets: list[str] = []
    try:
        secrets.append(targets.resolve(job["connection_ref"]).password)
    except targets.SecretError:
        pass
    try:
        apply(cfg, provider, job, out)
    except Exception as e:  # secret, Git, conexão com o banco: problema do hub, mas o deploy não aconteceu
        out.ok = False
        out.log.append(f"Erro do hub: {type(e).__name__}: {e}")
        log.warning("deploy %s: %s", job["id"], type(e).__name__)
    text = redact("\n\n".join(out.log), secrets)[-LOG_LIMIT:]
    status = "succeeded" if out.ok else "failed"

    try:
        with hub.transaction():
            hub.execute("""UPDATE deployments SET status = %s, log = %s, liquibase_deployment_id = %s,
                                  finished_at = now() WHERE id = %s""",
                        (status, text, out.liquibase_deployment_id, job["id"]))
            if not out.ok:
                _cancel_rest(hub, job["target_database_id"],
                             f"Não rodou: a versão {job['version_number']} falhou antes (deploy #{job['id']}).")
    finally:
        hub.execute(UNLOCK, (job["target_database_id"],))
    log.info("deploy %s terminou: %s", job["id"], status)
    return True


def recover_interrupted(hub: Connection) -> int:
    """Na subida: deployments `running` sem deployer segurando o lock do banco ficaram órfãos (o processo
    morreu no meio). Viram `failed`, e o resto da fila daquele banco vira `canceled`."""
    count = 0
    for r in hub.execute("SELECT id, target_database_id FROM deployments WHERE status = 'running'").fetchall():
        if not hub.execute(LOCK, (r["target_database_id"],)).fetchone()["ok"]:
            continue
        try:
            with hub.transaction():
                hub.execute("""UPDATE deployments SET status = 'failed', finished_at = now(),
                                      log = coalesce(log || E'\n\n', '') || %s
                               WHERE id = %s AND status = 'running'""",
                            ("O deployer parou no meio deste deploy. Confira na databasechangelog do banco se a "
                             "versão entrou; um deploy novo detecta isso sozinho. " + HINT_LOCK, r["id"]))
                _cancel_rest(hub, r["target_database_id"], f"Não rodou: o deploy #{r['id']} foi interrompido.")
            count += 1
        finally:
            hub.execute(UNLOCK, (r["target_database_id"],))
    return count
