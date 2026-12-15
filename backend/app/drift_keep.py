"""A requisição que mantém o drift de um banco ("Manter no banco"), usada pela API e pelo deployer."""
from __future__ import annotations

from psycopg import Connection

# Requisição de manter o drift deste banco ainda sem efeito nele: não recusada e não aplicada (sincronizada) no banco.
KEEP_OPEN = """SELECT r.id, r.title, r.status FROM requests r
                WHERE r.keeps_drift_target_id = %(t)s AND r.status <> 'rejected'
                  AND NOT EXISTS (SELECT 1 FROM migrations m JOIN applied_migrations a ON a.migration_id = m.id
                                  WHERE m.request_id = r.id AND a.target_database_id = %(t)s)
                ORDER BY r.id DESC LIMIT 1"""


def keep_request(conn: Connection, target_database_id: int) -> dict | None:
    """Enquanto ela existe, o hub não propõe nem aceita desfazer o mesmo drift."""
    return conn.execute(KEEP_OPEN, {"t": target_database_id}).fetchone()
