"""V0 de um banco cadastrado: o deployer conecta, tira o schema e registra como baseline do escopo do banco.

Pedida no cadastro (e no "tirar de novo") pela tela de Gestão: `target_databases.baseline_requested_at`. O deployer:
1. pega o banco (um de cada vez, sem deploy na fila nele) e marca `baseline_status = running`;
2. conecta com a conexão cadastrada (senha decifrada só aqui; o host:porta passa pela trava HUB_TARGET_ALLOWED) e
   tira `pg_dump --schema-only --no-owner --no-privileges` em SQL puro;
3. guarda o schema em `target_databases.baseline_sql` e marca `baseline_status = captured` (ou `error`, com o motivo
   sem a senha em `baseline_error`);
4. o worker, que é quem grava no repositório de changelogs, registra a baseline (`register_captured`, em
   app/baselines.py) e marca `ok`. O deployer só lê o Git.
Só lê o banco: nada é gravado nele.
"""
from __future__ import annotations

import logging
import os
import subprocess

from psycopg import Connection

from ..generation import target_scope
from ..git import GitProvider
from . import targets
from .run import redact

log = logging.getLogger("hub.deployer")
APP_NAME = "hub-deployer"

PICK = """
    SELECT t.id, t.client, t.environment, t.connection_ref, t.host, t.port, t.dbname, t.username, t.password_enc
    FROM target_databases t
    WHERE t.is_active AND t.baseline_requested_at IS NOT NULL {only}
      AND NOT EXISTS (SELECT 1 FROM deployments d WHERE d.target_database_id = t.id AND d.status IN ('queued', 'running'))
    ORDER BY t.baseline_requested_at, t.id
    LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
"""


def schema_dump(t: targets.Target, timeout: int = 300) -> str:
    """`pg_dump --schema-only` do banco em SQL puro, sem dono nem permissões."""
    r = subprocess.run(["pg_dump", "--schema-only", "--no-owner", "--no-privileges", "-h", t.host, "-p", str(t.port),
                        "-U", t.user, "-d", t.database],
                       env={**os.environ, "PGPASSWORD": t.password, "PGAPPNAME": APP_NAME, "PGCONNECT_TIMEOUT": "10"},
                       capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"pg_dump falhou: {r.stderr.strip()[:1000]}")
    return r.stdout


def capture_one(hub: Connection, provider: GitProvider, timeout: int = 300, only_target_id: int | None = None) -> bool:
    """Tira a v0 do próximo banco que pediu. Devolve False se nenhum pediu. `hub` em autocommit."""
    with hub.transaction():
        only = "AND t.id = %s" if only_target_id is not None else ""
        row = hub.execute(PICK.format(only=only), (only_target_id,) if only else ()).fetchone()
        if row is None:
            return False
        hub.execute("""UPDATE target_databases SET baseline_status = 'running', baseline_requested_at = NULL,
                              baseline_error = NULL WHERE id = %s""", (row["id"],))
    scope = target_scope(row["client"], row["environment"])
    secrets: list[str] = []
    try:
        t = targets.for_row(row)
        secrets.append(t.password)
        content = schema_dump(t, timeout)
        hub.execute("UPDATE target_databases SET baseline_status = 'captured', baseline_sql = %s WHERE id = %s",
                    (content, row["id"]))
        log.info("schema de %s tirado (%s bytes); o worker registra a v0", scope, len(content.encode()))
    except Exception as e:  # noqa: BLE001 — o motivo vai para a tela; o deployer segue
        msg = redact(f"{type(e).__name__}: {e}", secrets)[:2000]
        hub.execute("UPDATE target_databases SET baseline_status = 'error', baseline_error = %s WHERE id = %s",
                    (msg, row["id"]))
        log.warning("v0 de %s falhou: %s", scope, type(e).__name__)
    return True
