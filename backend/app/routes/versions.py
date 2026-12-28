"""Versões: as migrations mergeadas, com o número dado no merge."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection
from psycopg.types.json import Jsonb

from ..auth import current_user
from ..db import get_conn
from ..schemas import ScopeStr
from .requests import _apply_generation, _detail, _load
from .review import require_dba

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


@router.post("/{version_number}/revert", status_code=201)
def revert_version(version_number: int, user=Depends(require_dba), conn: Connection = Depends(get_conn, scope="function")):
    """Reverter para a frente: cria uma requisição no modo SQL que desfaz a versão.

    `sql` = o rollback da versão; `rollback_sql` = o SQL da versão (a reversão também pode ser desfeita).
    No modo SQL, os dois vêm da própria requisição. No modo guiado, vêm do último check que gerou o rollback
    (`result.rollback_sql`, guardado pelo checker). A reversão segue o caminho normal (check, aprovação, merge)
    e vira a próxima versão, aplicada em todos os bancos na ordem.
    """
    v = conn.execute(
        """SELECT m.id AS migration_id, r.id AS request_id, r.title, r.mode, r.scope, r.input
           FROM migrations m JOIN requests r ON r.id = m.request_id
           WHERE m.version_number = %s""", (version_number,)).fetchone()
    if v is None:
        raise HTTPException(404, f"Versão {version_number} não encontrada.")
    open_ = conn.execute("""SELECT id FROM requests WHERE reverts_version = %s AND status <> 'rejected'
                            ORDER BY id DESC LIMIT 1""", (version_number,)).fetchone()
    if open_:
        raise HTTPException(409, f"A versão {version_number} já tem a reversão #{open_['id']}.")
    sql_, rollback = undo_sql(conn, v, f"A versão {version_number}")
    title = f"Reverte v{version_number}: {v['title']}"
    new_id = conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input, reverts_version)
           VALUES (%s, %s, 'sql', %s, %s, %s) RETURNING id""",
        (user["id"], title, v["scope"], Jsonb({"sql": sql_, "rollback_sql": rollback}), version_number),
    ).fetchone()["id"]
    return _detail(conn, _apply_generation(conn, _load(conn, new_id), "request.created", user["id"]))


def undo_sql(conn: Connection, v: dict, what: str) -> tuple[str, str]:
    """(SQL que desfaz, SQL que refaz) de uma migration mergeada. `v`: migration_id, mode, input.

    No modo SQL, os dois vêm da própria requisição. No modo guiado, vêm do último check que gerou o rollback
    (`result.rollback_sql`, guardado pelo checker)."""
    if v["mode"] == "sql":
        return v["input"]["rollback_sql"], v["input"]["sql"]
    run = conn.execute(
        """SELECT result->>'rollback_sql' AS rollback_sql, result->>'generated_sql' AS generated_sql
           FROM check_runs WHERE migration_id = %s AND result->>'rollback_sql' IS NOT NULL
           ORDER BY id DESC LIMIT 1""", (v["migration_id"],)).fetchone()
    if run is None or not run["generated_sql"]:
        raise HTTPException(409, f"{what} é do modo guiado e não tem o SQL de rollback guardado "
                                 "(foi checada antes de o checker guardar). Crie a reversão à mão, no modo SQL, "
                                 "com o rollback como SQL.")
    return run["rollback_sql"], run["generated_sql"]
