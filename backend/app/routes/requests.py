"""Requisições: criar, listar, detalhar e corrigir. A geração roda na hora, a cada criação ou correção."""
from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection
from psycopg.types.json import Jsonb

from ..auth import current_user
from ..db import get_conn
from ..generation import GenerationError, generate
from ..schemas import RequestCreate, RequestUpdate, check_mode

router = APIRouter(prefix="/requests", tags=["requests"])

REQUEST_SELECT = """
    SELECT r.id, r.title, r.mode, r.scope, r.input, r.status, r.generation_error, r.branch, r.publish_error,
           r.created_at, r.updated_at,
           u.id AS requester_id, u.github_login AS requester_login, u.name AS requester_name
    FROM requests r
    JOIN users u ON u.id = r.requester_id
"""


def _request_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "requester": {"id": row["requester_id"], "github_login": row["requester_login"],
                      "name": row["requester_name"]},
        "title": row["title"],
        "mode": row["mode"],
        "scope": row["scope"],
        "input": row["input"],
        "status": row["status"],
        "generation_error": row["generation_error"],
        "branch": row["branch"],
        "publish_error": row["publish_error"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _run_generation(row: dict[str, Any]):
    """Devolve (arquivo, None) ou (None, motivo)."""
    try:
        f = generate(request_id=row["id"], title=row["title"], mode=row["mode"], scope=row["scope"],
                     input=row["input"], author=row["requester_login"])
        return f, None
    except GenerationError as e:
        return None, str(e)


def _load(conn: Connection, request_id: int) -> dict[str, Any]:
    row = conn.execute(REQUEST_SELECT + " WHERE r.id = %s", (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Requisição {request_id} não encontrada.")
    return row


def _apply_generation(conn: Connection, row: dict[str, Any]) -> dict[str, Any]:
    _, error = _run_generation(row)
    conn.execute(
        "UPDATE requests SET status = %s, generation_error = %s, updated_at = now() WHERE id = %s",
        ("generation_failed" if error else "generating", error, row["id"]),
    )
    return _load(conn, row["id"])


def _decision_out(d: dict[str, Any]) -> dict[str, Any]:
    user_id, login, name = d.pop("user_id"), d.pop("user_login"), d.pop("user_name")
    d["user"] = {"id": user_id, "github_login": login, "name": name} if user_id else None
    return d


def _detail(conn: Connection, row: dict[str, Any]) -> dict[str, Any]:
    out = _request_out(row)
    generated = None
    if row["status"] != "generation_failed":
        f, _ = _run_generation(row)
        generated = {"file_path": f.file_path, "content": f.content} if f else None
    out["generated_file"] = generated

    migrations = conn.execute(
        """SELECT id, request_id, changeset_id, file_path, scope, pr_url, commit_sha, version_number,
                  merged_at, merge_commit_sha, created_at,
                  id = max(id) OVER () AS is_latest_commit
           FROM migrations WHERE request_id = %s ORDER BY id DESC""",
        (row["id"],),
    ).fetchall()
    for m in migrations:
        m["check_runs"] = conn.execute(
            """SELECT id, migration_id, status, result, log, created_at, started_at, finished_at
               FROM check_runs WHERE migration_id = %s ORDER BY id DESC""", (m["id"],)).fetchall()
        # SQL do último dry-run que chegou a rodar
        m["generated_sql"] = next((c["result"]["generated_sql"] for c in m["check_runs"]
                                   if c["result"] and c["result"].get("generated_sql")), None)
        m["decisions"] = [_decision_out(d) for d in conn.execute(
            """SELECT d.id, d.migration_id, d.decision, d.origin, d.check_run_id, d.reason, d.created_at,
                      u.id AS user_id, u.github_login AS user_login, u.name AS user_name
               FROM decisions d LEFT JOIN users u ON u.id = d.user_id
               WHERE d.migration_id = %s ORDER BY d.id DESC""", (m["id"],)).fetchall()]
    out["migrations"] = migrations
    return out


def _encode_cursor(last_id: int) -> str:
    return base64.urlsafe_b64encode(str(last_id).encode()).decode()


def _decode_cursor(cursor: str) -> int:
    try:
        return int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception:
        raise HTTPException(400, "cursor inválido")


@router.post("", status_code=201)
def create_request(body: RequestCreate, user=Depends(current_user), conn: Connection = Depends(get_conn)):
    new_id = conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input)
           VALUES (%s, %s, %s, %s, %s) RETURNING id""",
        (user["id"], body.title, body.mode, body.scope, Jsonb(body.input.model_dump(exclude_none=True))),
    ).fetchone()["id"]
    row = _apply_generation(conn, _load(conn, new_id))
    return _detail(conn, row)


@router.get("")
def list_requests(
    status: str | None = None,
    requester_id: int | None = None,
    scope: str | None = None,
    mine: bool = False,
    limit: int = Query(25, ge=1, le=100),
    cursor: str | None = None,
    user=Depends(current_user),
    conn: Connection = Depends(get_conn),
):
    where, params = [], []
    if status:
        where.append("r.status = %s"); params.append(status)
    if requester_id is not None:
        where.append("r.requester_id = %s"); params.append(requester_id)
    if mine:
        where.append("r.requester_id = %s"); params.append(user["id"])
    if scope:
        where.append("r.scope = %s"); params.append(scope)
    if cursor:
        where.append("r.id < %s"); params.append(_decode_cursor(cursor))
    sql = REQUEST_SELECT + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.id DESC LIMIT %s"
    rows = conn.execute(sql, (*params, limit + 1)).fetchall()
    page = rows[:limit]
    next_cursor = _encode_cursor(page[-1]["id"]) if len(rows) > limit else None
    return {"items": [_request_out(r) for r in page], "next_cursor": next_cursor}


@router.get("/{request_id}")
def get_request(request_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn)):
    return _detail(conn, _load(conn, request_id))


@router.patch("/{request_id}")
def update_request(request_id: int, body: RequestUpdate, user=Depends(current_user),
                   conn: Connection = Depends(get_conn)):
    row = conn.execute(REQUEST_SELECT + " WHERE r.id = %s FOR UPDATE OF r", (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Requisição {request_id} não encontrada.")
    if row["requester_id"] != user["id"]:
        raise HTTPException(403, "Só quem pediu pode corrigir a requisição.")
    if row["status"] != "generation_failed":
        raise HTTPException(409, f"A requisição está em '{row['status']}'; só dá para corrigir em generation_failed.")
    if body.input is not None:
        try:
            check_mode(row["mode"], body.input)
        except ValueError as e:
            raise HTTPException(400, str(e))
    conn.execute(
        """UPDATE requests SET title = coalesce(%s, title), scope = coalesce(%s, scope),
                  input = coalesce(%s, input) WHERE id = %s""",
        (body.title, body.scope,
         Jsonb(body.input.model_dump(exclude_none=True)) if body.input is not None else None, request_id),
    )
    row = _apply_generation(conn, _load(conn, request_id))
    return _detail(conn, row)
