"""A rodada de checks de uma migration: um check por banco em que ela vale.

Uma migration de `<cliente>:<ambiente>` é checada só naquele banco; uma de `<cliente>`, nos bancos do cliente; uma de
`whitelabel:<ambiente>`, em cada banco ativo do ambiente; uma de `whitelabel`, em todos. Os checks criados juntos formam uma rodada (`check_runs.batch`). A requisição só anda quando a
rodada inteira termina (`check_batch_status`, no banco do hub).
"""
from __future__ import annotations

from psycopg import Connection

from .generation import is_shared, scope_parts


def db_scopes(conn: Connection, scope: str) -> list[str]:
    """Os bancos (escopo `cliente:ambiente` de cada um) em que uma migration do escopo é checada: o próprio banco, ou
    os bancos ativos que o escopo cobre, de dev para prod e por cliente."""
    if not is_shared(scope):
        return [scope]
    client, env = scope_parts(scope)
    return [r["scope"] for r in conn.execute(
        """SELECT client || ':' || environment AS scope FROM target_databases
           WHERE is_active AND (%(c)s = 'whitelabel' OR client = %(c)s) AND (%(e)s::text IS NULL OR environment = %(e)s)
           ORDER BY array_position(ARRAY['dev', 'stg', 'prod'], environment), client""",
        {"c": client, "e": env}).fetchall()]


def enqueue(conn: Connection, migration_id: int, scope: str, requested_by: int | None = None) -> list[int]:
    """Cria a rodada: um check por banco. Sem banco ativo no ambiente, um check sem banco, que o runner fecha com
    erro do hub ("cadastre um banco"). Devolve os ids dos checks, na ordem dos bancos."""
    scopes: list[str | None] = list(db_scopes(conn, scope)) or [None]
    batch = conn.execute("SELECT nextval('check_run_batch_seq') AS b").fetchone()["b"]
    return [conn.execute(
        """INSERT INTO check_runs (migration_id, scope, batch, requested_by) VALUES (%s, %s, %s, %s) RETURNING id""",
        (migration_id, s, batch, requested_by)).fetchone()["id"] for s in scopes]
