"""Drift de um banco de destino: a última comparação com o esperado e o pedido de comparar agora.

- `GET /target-databases/{id}/drift`: a última comparação (com itens, SQL de volta e motivos) e o histórico.
- `POST /target-databases/{id}/drift`: põe uma comparação na fila (202). Quem compara é o deployer, quando a fila de
  deploys do banco está vazia. Pede a permissão de deploy do ambiente do banco ou `can_approve` (DBA).

A comparação diária entra sozinha (HUB_DRIFT_INTERVAL_HOURS no deployer). A API não acessa o banco de destino.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection, errors

from ..auth import current_user
from ..db import get_conn
from .deployments import _target_or_404

router = APIRouter(tags=["drift"])

COLS = """c.id, c.target_database_id, c.status, c.color, c.expected_versions, c.items, c.script_sql, c.reasons,
          c.log, c.created_at, c.started_at, c.finished_at,
          u.id AS user_id, u.github_login AS user_login, u.name AS user_name"""
HISTORY = 20


def _out(row: dict) -> dict:
    uid, login, name = row.pop("user_id"), row.pop("user_login"), row.pop("user_name")
    row["requested_by"] = None if uid is None else {"id": uid, "github_login": login, "name": name}
    return row


@router.get("/target-databases/{target_database_id}/drift")
def get_drift(target_database_id: int, user=Depends(current_user),
              conn: Connection = Depends(get_conn, scope="function")):
    _target_or_404(conn, target_database_id)
    latest = conn.execute(f"""SELECT {COLS} FROM drift_checks c LEFT JOIN users u ON u.id = c.requested_by
                              WHERE c.target_database_id = %s ORDER BY c.id DESC LIMIT 1""",
                          (target_database_id,)).fetchone()
    history = conn.execute(
        """SELECT c.id, c.status, c.color, c.created_at, c.finished_at, jsonb_array_length(coalesce(c.items, '[]'))
                  AS item_count
           FROM drift_checks c WHERE c.target_database_id = %s ORDER BY c.id DESC LIMIT %s""",
        (target_database_id, HISTORY)).fetchall()
    return {"latest": _out(latest) if latest else None, "history": history}


@router.post("/target-databases/{target_database_id}/drift", status_code=202)
def request_drift(target_database_id: int, user=Depends(current_user),
                  conn: Connection = Depends(get_conn, scope="function")):
    t = _target_or_404(conn, target_database_id)
    if not (user.get(f"can_deploy_{t['environment']}") or user.get("can_approve")):
        raise HTTPException(403, f"Comparar o drift pede permissão de deploy em {t['environment']} "
                                 f"(can_deploy_{t['environment']}) ou de DBA (can_approve).")
    try:
        row = conn.execute("""INSERT INTO drift_checks (target_database_id, requested_by) VALUES (%s, %s)
                              RETURNING id""", (target_database_id, user["id"])).fetchone()
    except errors.UniqueViolation:
        raise HTTPException(409, "Já tem uma comparação de drift na fila ou rodando neste banco.") from None
    latest = conn.execute(f"""SELECT {COLS} FROM drift_checks c LEFT JOIN users u ON u.id = c.requested_by
                              WHERE c.id = %s""", (row["id"],)).fetchone()
    return _out(latest)
