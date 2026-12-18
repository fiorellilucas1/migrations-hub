"""Versões na linha de cada escopo (WL 43, flamengo 8): listar, detalhar e reverter."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection
from psycopg.types.json import Jsonb

from .. import releases
from ..auth import current_user
from ..db import get_conn
from ..schemas import ScopeStr
from .requests import _apply_generation, _detail as _req_detail, _load as _req_load
from .review import require_dba
from .versions import undo_sql

router = APIRouter(prefix="/releases", tags=["releases"])

RELEASE_SELECT = f"""SELECT {releases.RELEASE_COLUMNS.replace("r.created_by", "u.github_login AS created_by")},
                            m.version_number, m.request_id, q.title
                       FROM releases r JOIN migrations m ON m.release_id = r.id JOIN requests q ON q.id = m.request_id
                       LEFT JOIN users u ON u.id = r.created_by"""


def _out(rel: dict[str, Any]) -> dict[str, Any]:
    return {**rel, "label": releases.label(rel)}


def _load(conn: Connection, release_id: int) -> dict[str, Any]:
    rel = conn.execute(RELEASE_SELECT + " WHERE r.id = %s", (release_id,)).fetchone()
    if rel is None:
        raise HTTPException(404, f"Versão {release_id} não encontrada.")
    return rel


@router.get("")
def list_releases(scope: ScopeStr | None = None, limit: int = Query(200, ge=1, le=200), user=Depends(current_user),
                  conn: Connection = Depends(get_conn, scope="function")):
    """Da mais nova para a mais antiga, na ordem em que foram aprovadas. `scope` deixa só a linha dele."""
    rows = conn.execute(RELEASE_SELECT + " WHERE r.scope = coalesce(%s, r.scope) ORDER BY m.version_number DESC LIMIT %s",
                        (scope, limit)).fetchall()
    return {"items": [_out(r) for r in rows]}


@router.get("/{release_id}")
def get_release(release_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return _out(_load(conn, release_id))


@router.post("/{release_id}/revert", status_code=201)
def revert_release(release_id: int, user=Depends(require_dba), conn: Connection = Depends(get_conn, scope="function")):
    """Reverter para a frente: uma requisição no modo SQL que desfaz a versão (`rollback_sql` a refaz). Segue o caminho
    normal (check e aprovação) e vira a próxima versão da mesma linha, aplicada nos bancos pelo deploy."""
    rel = _load(conn, release_id)
    label = releases.label(rel)
    open_ = conn.execute("""SELECT id FROM requests WHERE reverts_release_id = %s AND status <> 'rejected'
                            ORDER BY id DESC LIMIT 1""", (release_id,)).fetchone()
    if open_:
        raise HTTPException(409, f"A versão {label} já tem a reversão #{open_['id']}.")
    v = conn.execute("""SELECT m.id AS migration_id, r.title, r.mode, r.input, r.jira_issue_key, r.jira_issue_summary
                          FROM migrations m JOIN requests r ON r.id = m.request_id WHERE m.release_id = %s""",
                     (release_id,)).fetchone()
    sql_, rollback = undo_sql(conn, v, f"A versão {label}")
    new_id = conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input, reverts_release_id, jira_issue_key,
                                 jira_issue_summary)
           VALUES (%s, %s, 'sql', %s, %s, %s, %s, %s) RETURNING id""",
        (user["id"], f"Reverte {label}: {v['title']}", rel["scope"], Jsonb({"sql": sql_, "rollback_sql": rollback}),
         release_id, v["jira_issue_key"], v["jira_issue_summary"]),
    ).fetchone()["id"]
    return _req_detail(conn, _apply_generation(conn, _req_load(conn, new_id), "request.created", user["id"]))
