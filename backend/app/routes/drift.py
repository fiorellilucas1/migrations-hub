"""Drift de um banco de destino: a última comparação com o esperado e o pedido de comparar agora.

- `GET /target-databases/{id}/drift`: a última comparação (com itens, SQL de volta e motivos) e o histórico.
- `POST /target-databases/{id}/drift`: põe uma comparação na fila (202). Quem compara é o deployer, quando a fila de
  deploys do banco está vazia. Pede a permissão de deploy do ambiente do banco ou `can_approve` (DBA).

Correção (amarelo): o deployer abre sozinho uma correção só para o banco.
- `GET /drift-fixes`: correções por status (padrão: as que esperam o DBA), para a Fila do DBA.
- `POST /drift-fixes/{id}/decision`: o DBA (`can_approve`) aprova ou recusa (com motivo). Aprovada, o deployer
  compara de novo e roda o SQL de volta no banco se ele ainda for o mesmo.

A comparação diária entra sozinha (HUB_DRIFT_INTERVAL_HOURS no deployer). A API não acessa o banco de destino.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection, errors

from .. import alerts
from ..auth import current_user
from ..db import get_conn
from ..schemas import DriftFixDecision
from .deployments import _target_or_404

router = APIRouter(tags=["drift"])

COLS = """c.id, c.target_database_id, c.status, c.color, c.expected_versions, c.items, c.script_sql, c.reasons,
          (SELECT coalesce(jsonb_agg(x.l ORDER BY x.o), '[]') FROM
             (SELECT coalesce(release_label(m.release_id), '#' || m.request_id) AS l, min(m.version_number) AS o
              FROM migrations m WHERE m.version_number = ANY(c.expected_versions) GROUP BY 1) x) AS expected_releases,
          c.log, c.created_at, c.started_at, c.finished_at,
          u.id AS user_id, u.github_login AS user_login, u.name AS user_name"""
HISTORY = 20
FIX_COLS = """f.id, f.target_database_id, t.client, t.environment, f.drift_check_id, f.script_sql, f.lint, f.status, f.reason,
              f.log, f.created_at, f.decided_at, f.started_at, f.finished_at,
              u.id AS user_id, u.github_login AS user_login, u.name AS user_name
              FROM drift_fixes f JOIN target_databases t ON t.id = f.target_database_id
              LEFT JOIN users u ON u.id = f.decided_by"""
FIX_STATUSES = ("awaiting_dba", "approved", "running", "applied", "failed", "rejected", "superseded")


def _fix_out(row: dict) -> dict:
    uid, login, name = row.pop("user_id"), row.pop("user_login"), row.pop("user_name")
    row["decided_by"] = None if uid is None else {"id": uid, "github_login": login, "name": name}
    return row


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
    fix = conn.execute(f"SELECT {FIX_COLS} WHERE f.target_database_id = %s ORDER BY f.id DESC LIMIT 1",
                       (target_database_id,)).fetchone()
    return {"latest": _out(latest) if latest else None, "history": history, "fix": _fix_out(fix) if fix else None}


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


@router.get("/drift-fixes")
def list_drift_fixes(status: str = Query("awaiting_dba"), user=Depends(current_user),
                     conn: Connection = Depends(get_conn, scope="function")):
    if status not in FIX_STATUSES:
        raise HTTPException(400, f"status inválido: use {', '.join(FIX_STATUSES)}")
    rows = conn.execute(f"SELECT {FIX_COLS} WHERE f.status = %s AND t.is_active ORDER BY f.id", (status,)).fetchall()
    return {"items": [_fix_out(r) for r in rows]}


@router.post("/drift-fixes/{fix_id}/decision")
def decide_drift_fix(fix_id: int, body: DriftFixDecision, user=Depends(current_user),
                     conn: Connection = Depends(get_conn, scope="function")):
    if not user.get("can_approve"):
        raise HTTPException(403, "Só DBA com permissão de aprovar (can_approve) decide a correção de drift.")
    fix = conn.execute("SELECT id, status FROM drift_fixes WHERE id = %s FOR UPDATE", (fix_id,)).fetchone()
    if fix is None:
        raise HTTPException(404, f"Correção de drift {fix_id} não encontrada.")
    if fix["status"] != "awaiting_dba":
        raise HTTPException(409, f"A correção {fix_id} não está esperando o DBA (está {fix['status']}).")
    reason = (body.reason or "").strip() or None
    if body.decision == "rejected" and not reason:
        raise HTTPException(400, "Recusar pede o motivo.")
    conn.execute("""UPDATE drift_fixes SET status = %s, decided_by = %s, decided_at = now(), reason = %s,
                           finished_at = CASE WHEN %s = 'rejected' THEN now() END
                    WHERE id = %s""", (body.decision, user["id"], reason, body.decision, fix_id))
    target = conn.execute("SELECT target_database_id FROM drift_fixes WHERE id = %s", (fix_id,)).fetchone()
    alerts.emit(conn, "drift.fix_approved" if body.decision == "approved" else "drift.fix_rejected",
                target_database_id=target["target_database_id"], drift_fix_id=fix_id, actor_id=user["id"])
    return _fix_out(conn.execute(f"SELECT {FIX_COLS} WHERE f.id = %s", (fix_id,)).fetchone())
