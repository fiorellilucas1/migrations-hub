"""Versões: as migrations mergeadas, com o número dado no merge."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

from ..auth import current_user
from ..db import get_conn
from ..schemas import ScopeStr

router = APIRouter(prefix="/versions", tags=["versions"])


@router.get("")
def list_versions(scope: ScopeStr | None = None, limit: int = Query(25, ge=1, le=100), cursor: str | None = None,
                  user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """Da maior versão para a menor. `cursor` é o número da última versão da página anterior."""
    where, params = ["m.version_number IS NOT NULL"], []
    if scope:
        where.append("m.scope = %s"); params.append(scope)
    if cursor:
        if not cursor.isdigit():
            raise HTTPException(400, "cursor inválido")
        where.append("m.version_number < %s"); params.append(int(cursor))
    rows = conn.execute(
        f"""SELECT m.version_number, m.id AS migration_id, m.request_id, r.title, m.scope, m.merged_at,
                   m.merge_commit_sha
            FROM migrations m JOIN requests r ON r.id = m.request_id
            WHERE {' AND '.join(where)} ORDER BY m.version_number DESC LIMIT %s""",
        (*params, limit + 1)).fetchall()
    page = rows[:limit]
    return {"items": page, "next_cursor": str(page[-1]["version_number"]) if len(rows) > limit else None}
