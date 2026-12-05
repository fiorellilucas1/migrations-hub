"""Os checks de uma migration: um só, no escopo dela.

Num escopo, o check parte da v0 do escopo e aplica as versões que valem para ele: em `whitelabel`, as do whitelabel;
num cliente, as do whitelabel e as do cliente. A tabela guarda a rodada (`check_runs.batch`), que hoje tem um check.
"""
from __future__ import annotations

from psycopg import Connection


def enqueue(conn: Connection, migration_id: int, scope: str, requested_by: int | None = None) -> list[int]:
    """Coloca o check da migration na fila. Devolve [id do check]."""
    batch = conn.execute("SELECT nextval('check_run_batch_seq') AS b").fetchone()["b"]
    return [conn.execute(
        """INSERT INTO check_runs (migration_id, scope, batch, requested_by) VALUES (%s, %s, %s, %s) RETURNING id""",
        (migration_id, scope, batch, requested_by)).fetchone()["id"]]
