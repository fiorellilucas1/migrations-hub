"""Deployer: pega um `deployment` em `queued` e aplica (ou desfaz) a versão no banco de destino com o Liquibase.

Fluxo de um deployment `apply` (uma versão num banco):
1. confere a `databasechangelog` do banco: se o changeset já está lá, a versão já foi aplicada (fora do hub
   ou num deploy interrompido). Fica `succeeded`, com isso no log, e o Liquibase não roda;
2. monta um changelog só com o arquivo da versão (lido do commit de merge) e roda `liquibase update`
   com o filtro de label do banco (`whitelabel or <cliente>`);
3. confere de novo a `databasechangelog`: o changeset tem que estar lá. Grava o DEPLOYMENT_ID dele.

Fluxo de um deployment `rollback`:
1. se o changeset não está na `databasechangelog`, a versão já foi desfeita (fora do hub): `succeeded` sem rodar;
2. `liquibase rollback-count --count=1` com um changelog só com o arquivo da versão e o mesmo filtro de label;
3. confere que o changeset saiu da `databasechangelog`. Se a versão teve aviso de operação irreversível no
   check, o log lembra que o rollback recria a estrutura, mas não os dados.

Falhou: o deployment fica `failed` e os seguintes do mesmo banco, ainda na fila, ficam `canceled`.
Um deploy por banco de cada vez: o próximo de um banco só sai quando nenhum outro está rodando nele,
e o deployer segura um advisory lock do banco enquanto aplica.

A senha do banco vai só por variável de ambiente para o Liquibase e é trocada por *** no log.
"""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from .. import alerts, heartbeat
from ..generation import target_labels
from ..git import GitProvider
from ..checker.liquibase import Liquibase
from . import targets

log = logging.getLogger("hub.deployer")

LOG_LIMIT = 100_000
LOCK = "SELECT pg_try_advisory_lock(hashtext('hub-deploy'), %s::int) AS ok"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('hub-deploy'), %s::int)"
HINT_LOCK = ("Se o Liquibase foi interrompido, o banco pode ter ficado com a databasechangeloglock presa: "
             "confira que nada está rodando nele e libere com `liquibase release-locks`.")


HINT_UNDONE = ("Desfeita só neste banco: a requisição #{r}{v} voltou a ficar pendente neste banco, e o "
                  "próximo deploy a aplica de novo. Para desfazer de vez, reverta a versão (Reverter… na tela do "
                  "banco): a reversão vira a próxima versão da linha e é aplicada em todos os bancos na ordem.")
LOCK_TIMEOUT = re.compile(r"^\d+(ms|s|min)?$")
HINT_LOCK_TIMEOUT = ("O banco de destino tinha um lock na tabela por mais que o lock_timeout ({value}, "
                     "HUB_DEPLOY_LOCK_TIMEOUT): o comando foi cancelado e a transação do changeset desfeita, nada "
                     "ficou aplicado. Tente de novo quando a tabela estiver livre.")


@dataclass(frozen=True)
class DeployerConfig:
    timeout: int = 300
    # Quanto o ALTER espera por um lock no banco de destino antes de desistir. Sem isso, um deploy numa tabela
    # ocupada fica parado até o HUB_DEPLOY_TIMEOUT, segurando a fila das outras queries da tabela atrás dele.
    lock_timeout: str = "10s"

    @classmethod
    def from_env(cls) -> "DeployerConfig":
        lock_timeout = os.environ.get("HUB_DEPLOY_LOCK_TIMEOUT", "10s").strip()
        if not LOCK_TIMEOUT.match(lock_timeout):
            raise ValueError(f"HUB_DEPLOY_LOCK_TIMEOUT inválido: {lock_timeout!r} (use por exemplo 10s, 500ms, 1min)")
        return cls(timeout=int(os.environ.get("HUB_DEPLOY_TIMEOUT", "300")), lock_timeout=lock_timeout)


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
    """Filtro de label do banco do cliente: as versões do whitelabel e as do cliente."""
    return target_labels(client)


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


def changesets_since(target: targets.Target, changeset_id: str, file_path: str) -> int:
    """Quantos changesets o banco tem do mais novo até este, contando com ele. O rollback-count olha os N últimos da
    databasechangelog e só desfaz os que estão no changelog: como o nosso só tem este arquivo, N chega até ele sem
    tocar nos que vieram depois (da outra linha)."""
    with psycopg.connect(host=target.host, port=target.port, dbname=target.database, user=target.user,
                         password=target.password, connect_timeout=10, row_factory=dict_row) as conn:
        return conn.execute(
            """SELECT count(*) AS n FROM public.databasechangelog WHERE (dateexecuted, orderexecuted) >=
                 (SELECT dateexecuted, orderexecuted FROM public.databasechangelog WHERE id = %s AND filename = %s
                  ORDER BY dateexecuted DESC, orderexecuted DESC LIMIT 1)""", (changeset_id, file_path)).fetchone()["n"]


def _liquibase(cfg: DeployerConfig, provider: GitProvider, job: dict[str, Any], target: targets.Target,
               command: list[str], out: Result) -> bool:
    """Roda um comando do Liquibase com um changelog só com o arquivo da versão (lido do commit de merge)."""
    labels = labels_for(job["client"])
    content = provider.read_file(job["merge_commit_sha"], job["file_path"])
    with tempfile.TemporaryDirectory(prefix=f"deploy_{job['id']}_") as tmp:
        workdir = Path(tmp)
        (workdir / job["file_path"]).parent.mkdir(parents=True, exist_ok=True)
        (workdir / job["file_path"]).write_text(content + "\n")
        (workdir / "master.json").write_text(json.dumps({"databaseChangeLog": [{"include": {"file": job["file_path"]}}]}))
        lb = Liquibase(host=target.host, port=target.port, user=target.user, password=target.password,
                       timeout=cfg.timeout, url_params=f"options=-c%20lock_timeout%3D{cfg.lock_timeout}")
        r = lb.run(target.database, workdir, "master.json", command, label_filter=labels)
    out.log.append(f"### liquibase {' '.join(command)} --label-filter=\"{labels}\" (exit {r.exit_code}, {r.seconds}s)\n{r.output}")
    if not r.ok and r.exit_code == -1:
        out.log.append(f"O Liquibase passou de {cfg.timeout}s (HUB_DEPLOY_TIMEOUT) e foi interrompido. {HINT_LOCK}")
    elif not r.ok and "lock timeout" in r.output:
        out.log.append(HINT_LOCK_TIMEOUT.format(value=cfg.lock_timeout))
    return r.ok


def _rel(job: dict[str, Any]) -> str:
    """" (versão WL 43)" ou "" para migration sem versão."""
    return f" (versão {job['release_label']})" if job.get("release_label") else ""


def _header(job: dict[str, Any], target: targets.Target) -> str:
    what = "rollback" if job["kind"] == "rollback" else "deploy"
    return (f"{what} #{job['id']}: requisição #{job['request_id']}{_rel(job)} ({job['file_path']}, changeset "
            f"{job['changeset_id']}) em {job['client']}/{job['environment']} "
            f"(banco {target.database} em {target.host}:{target.port})")


def rollback(cfg: DeployerConfig, provider: GitProvider, job: dict[str, Any], out: Result) -> None:
    """Desfaz uma versão. Preenche `out`; exceções sobem para quem chamou (viram `failed`)."""
    target = targets.for_row(job)
    out.log.append(_header(job, target))
    row = changelog_row(target, job["changeset_id"], job["file_path"])
    if row is None:
        out.ok = True
        out.log.append("A versão não está na databasechangelog deste banco: já tinha sido desfeita fora do hub. "
                       "O Liquibase não rodou.")
        return
    if job.get("irreversible"):
        out.log.append("Atenção: o check desta versão avisou de operação irreversível. O rollback recria a "
                       "estrutura, mas não os dados que ela apagou.")
    if not _liquibase(cfg, provider, job, target, ["rollback-count", f"--count={changesets_since(target, job['changeset_id'], job['file_path'])}"], out):
        return
    if changelog_row(target, job["changeset_id"], job["file_path"]) is not None:
        out.log.append("O Liquibase terminou sem erro, mas o changeset continua na databasechangelog do banco.")
        return
    # O rollback não cria DEPLOYMENT_ID: guarda o do deploy que foi desfeito.
    out.ok, out.liquibase_deployment_id = True, row["deployment_id"]
    out.log.append(HINT_UNDONE.format(r=job["request_id"], v=_rel(job)))


def apply(cfg: DeployerConfig, provider: GitProvider, job: dict[str, Any], out: Result) -> None:
    """Aplica uma versão. Preenche `out`; exceções sobem para quem chamou (viram `failed`)."""
    target = targets.for_row(job)
    labels = labels_for(job["client"])
    out.log.append(_header(job, target))

    row = changelog_row(target, job["changeset_id"], job["file_path"])
    if row is not None:
        out.ok, out.liquibase_deployment_id = True, row["deployment_id"]
        out.log.append(f"A versão já estava aplicada neste banco (databasechangelog, {row['dateexecuted']}), "
                       "fora do hub ou num deploy interrompido. O Liquibase não rodou.")
        return

    # Drift mantido: a mudança já está neste banco (foi daqui que ela saiu). Só registra o changeset.
    kept = job.get("keeps_drift_target_id") == job["target_database_id"]
    if kept:
        out.log.append("Drift mantido neste banco: a mudança já está aqui. O Liquibase só registra o changeset na "
                       "databasechangelog (changelog-sync), sem rodar o SQL.")
    if not _liquibase(cfg, provider, job, target, ["changelog-sync" if kept else "update"], out):
        return

    row = changelog_row(target, job["changeset_id"], job["file_path"])
    if row is None:
        out.log.append(f"O Liquibase terminou sem erro, mas o changeset não está na databasechangelog do banco. "
                       f"Confira o label do arquivo (escopo {job['scope']}) e o filtro ({labels}).")
        return
    out.ok, out.liquibase_deployment_id = True, row["deployment_id"]


# --- fila e registro -------------------------------------------------------

PICK = """
    SELECT d.id, d.kind, d.target_database_id, m.id AS migration_id, m.version_number, m.file_path, m.changeset_id,
           m.request_id, release_label(m.release_id) AS release_label,
           (SELECT r.keeps_drift_target_id FROM requests r WHERE r.id = m.request_id) AS keeps_drift_target_id,
           m.scope, m.merge_commit_sha, t.client, t.environment, t.connection_ref, t.host, t.port, t.dbname,
           t.username, t.password_enc,
           coalesce((SELECT c.result->'warnings' @> jsonb_build_array(jsonb_build_object('rule', 'irreversible')) FROM check_runs c
                     WHERE c.migration_id = m.id AND c.result IS NOT NULL ORDER BY c.id DESC LIMIT 1), false)
               AS irreversible
    FROM deployments d
    JOIN migrations m ON m.id = d.migration_id
    JOIN target_databases t ON t.id = d.target_database_id
    WHERE d.status = 'queued' {only}
      AND d.id = (SELECT min(q.id) FROM deployments q
                  WHERE q.target_database_id = d.target_database_id AND q.status = 'queued')
      AND NOT EXISTS (SELECT 1 FROM deployments r
                      WHERE r.target_database_id = d.target_database_id AND r.status = 'running')
    ORDER BY d.id
    LIMIT 1
    FOR UPDATE OF d SKIP LOCKED
"""


# Um banco roda um deploy por vez: conta os bancos parados, não os deploys, senão um lote num banco só subiria
# instâncias que não teriam o que fazer.
WAITING = """
    SELECT count(DISTINCT d.target_database_id) AS n FROM deployments d
    WHERE d.status = 'queued' AND d.created_at <= now() - make_interval(secs => %s)
      AND NOT EXISTS (SELECT 1 FROM deployments r
                      WHERE r.target_database_id = d.target_database_id AND r.status = 'running')
"""


def waiting(hub: Connection, seconds: float) -> int:
    """Quantos bancos têm deploy na fila há mais de `seconds` e nenhum rodando (para o app/scaler.py)."""
    return hub.execute(WAITING, (seconds,)).fetchone()["n"]


def _cancel_rest(hub: Connection, target_database_id: int, reason: str) -> None:
    ids = [r["id"] for r in hub.execute("""UPDATE deployments SET status = 'canceled', finished_at = now(), log = %s
                                          WHERE target_database_id = %s AND status = 'queued' RETURNING id""",
                                       (reason, target_database_id)).fetchall()]
    if ids:  # um alerta só para o lote cancelado
        alerts.emit(hub, "deploy.canceled", deployment_id=min(ids), target_database_id=target_database_id,
                    count=len(ids), reason=reason)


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

    heartbeat.doing("deploy", deployment_id=job["id"], target_database_id=job["target_database_id"])
    log.info("deploy %s (%s): requisição #%s%s no banco %s", job["id"], job["kind"], job["request_id"], _rel(job),
             job["target_database_id"])
    out = Result()
    secrets: list[str] = []
    try:
        secrets.append(targets.for_row(job).password)
    except targets.SecretError:
        pass
    try:
        (rollback if job["kind"] == "rollback" else apply)(cfg, provider, job, out)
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
            alerts.emit(hub, f"deploy.{status}", deployment_id=job["id"],
                        target_database_id=job["target_database_id"])
            if not out.ok:
                _cancel_rest(hub, job["target_database_id"],
                             f"Não rodou: {'o rollback da' if job['kind'] == 'rollback' else 'a'} requisição "
                             f"#{job['request_id']}{_rel(job)} falhou antes (deploy #{job['id']}).")
    finally:
        hub.execute(UNLOCK, (job["target_database_id"],))
    log.info("deploy %s terminou: %s", job["id"], status)
    return True


def recover_interrupted(hub: Connection) -> int:
    """Na subida e quando um deployer extra cai: deployments `running` sem deployer segurando o lock do banco ficaram órfãos (o processo
    morreu no meio). Viram `failed`, e o resto da fila daquele banco vira `canceled`."""
    count = 0
    for r in hub.execute("SELECT id, target_database_id FROM deployments WHERE status = 'running'").fetchall():
        if not hub.execute(LOCK, (r["target_database_id"],)).fetchone()["ok"]:
            continue
        try:
            with hub.transaction():
                # Entre o SELECT e o lock o dono pode ter terminado: só mexe (e só avisa) se ainda está `running`.
                if not hub.execute(
                        """UPDATE deployments SET status = 'failed', finished_at = now(),
                                  log = coalesce(log || E'\n\n', '') || %s
                           WHERE id = %s AND status = 'running' RETURNING id""",
                        ("O deployer parou no meio deste deploy. Confira na databasechangelog do banco se a "
                         "versão entrou; um deploy novo detecta isso sozinho. " + HINT_LOCK, r["id"])).fetchone():
                    continue
                alerts.emit(hub, "deploy.failed", deployment_id=r["id"], target_database_id=r["target_database_id"])
                _cancel_rest(hub, r["target_database_id"], f"Não rodou: o deploy #{r['id']} foi interrompido.")
            count += 1
        finally:
            hub.execute(UNLOCK, (r["target_database_id"],))
    return count
