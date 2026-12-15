"""Revisão do DBA: fila, detalhe da migration, aprovar/reprovar e "testar agora".

Regras:
- a fila e o "testar agora" são de DBA; aprovar ou reprovar exige DBA com `can_approve`;
- só o commit mais recente da requisição, com o último check `succeeded`, em `awaiting_dba` e sem
  decisão de DBA pode ser decidido (a decisão fica presa ao commit: um commit novo invalida);
- quem pediu não aprova a própria requisição (pode reprovar), a não ser com `can_self_approve`;
- aprovar com aviso de operação irreversível exige `acknowledge_irreversible: true`;
- aprovar já põe a requisição na versão da demanda, na mesma transação, e exige o check em dia.
"""
from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg import Connection

from .. import alerts, checks, releases, views
from ..auth import current_user
from ..db import get_conn
from ..schemas import DecisionCreate
from .requests import REQUEST_SELECT, _request_out, enter_release

router = APIRouter(tags=["review"])


def require_dba(user=Depends(current_user)) -> dict[str, Any]:
    if user["role"] != "dba":
        raise HTTPException(403, "Só DBA.")
    return user


def _encode(i: int) -> str:
    return base64.urlsafe_b64encode(str(i).encode()).decode()


def _decode(cursor: str) -> int:
    try:
        return int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception:
        raise HTTPException(400, "cursor inválido")


def _migration_or_404(conn: Connection, migration_id: int, *, lock: bool = False) -> dict[str, Any]:
    m = views.load_migration(conn, migration_id, lock=lock)
    if m is None:
        raise HTTPException(404, f"Migration {migration_id} não encontrada.")
    return m


@router.get("/migrations/{migration_id}")
def get_migration(migration_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return views.migration_out(conn, _migration_or_404(conn, migration_id))


@router.get("/review-queue")
def review_queue(limit: int = Query(25, ge=1, le=100), cursor: str | None = None,
                 user=Depends(require_dba), conn: Connection = Depends(get_conn, scope="function")):
    """Requisições em awaiting_dba cujo commit mais recente passou nos checks e não tem decisão de DBA."""
    after = _decode(cursor) if cursor else 0
    rows = conn.execute(
        REQUEST_SELECT + """
        JOIN LATERAL (SELECT max(id) AS id FROM migrations WHERE request_id = r.id) lm ON true
        WHERE r.status = 'awaiting_dba' AND r.id > %s
          AND check_batch_status(lm.id) = 'succeeded'
          AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.migration_id = lm.id AND d.origin = 'dba')
        ORDER BY r.id LIMIT %s""",
        (after, limit + 1)).fetchall()
    page = rows[:limit]
    items = []
    for r in page:
        m = conn.execute(f"SELECT {views.MIGRATION_COLUMNS} FROM migrations m WHERE m.request_id = %s "
                         "ORDER BY m.id DESC LIMIT 1", (r["id"],)).fetchone()
        items.append({"request": _request_out(r), "migration": views.migration_out(conn, m)})
    return {"items": items, "next_cursor": _encode(page[-1]["id"]) if len(rows) > limit else None}


@router.post("/migrations/{migration_id}/decisions", status_code=201)
def create_decision(migration_id: int, body: DecisionCreate, request: Request, user=Depends(require_dba),
                    conn: Connection = Depends(get_conn, scope="function")):
    if not user["can_approve"]:
        raise HTTPException(403, "Este DBA não tem permissão para aprovar ou reprovar (can_approve).")
    if body.decision == "approved":
        releases.lock(conn)
    m = _migration_or_404(conn, migration_id, lock=True)
    req = conn.execute(REQUEST_SELECT + " WHERE r.id = %s FOR UPDATE OF r", (m["request_id"],)).fetchone()
    if body.decision == "approved" and req["requester_id"] == user["id"] and not user["can_self_approve"]:
        raise HTTPException(403, "Você não pode aprovar sua própria requisição. Peça a outro DBA.")
    if not m["is_latest_commit"]:
        raise HTTPException(409, "Esta migration não é o commit mais recente da requisição.")
    if views.has_dba_decision(conn, migration_id):
        raise HTTPException(409, "Este commit já tem decisão de DBA.")
    if req["status"] != "awaiting_dba":
        raise HTTPException(409, f"A requisição está em '{req['status']}', não em awaiting_dba.")
    runs = views.check_runs(conn, migration_id)
    if views.batch_status(runs) != "succeeded":
        raise HTTPException(409, "A última rodada de checks deste commit não passou em todos os bancos.")
    irreversible = [w for w in (runs[0]["result"] or {}).get("warnings", []) if w.get("rule") == "irreversible"]
    if body.decision == "approved" and irreversible and not body.acknowledge_irreversible:
        raise HTTPException(409, "A migration tem operação irreversível; para aprovar, confirme com "
                                 "acknowledge_irreversible: true. " + irreversible[0]["statement"])

    d = conn.execute(
        """INSERT INTO decisions (migration_id, decision, origin, user_id, reason)
           VALUES (%s, %s, 'dba', %s, %s) RETURNING id""",
        (migration_id, body.decision, user["id"], body.reason)).fetchone()
    if body.decision == "approved":
        rel = enter_release(conn, request.app, req, m, user)   # requisição: merged
        alerts.emit(conn, "request.approved", request_id=req["id"], actor_id=user["id"], reason=body.reason,
                    release=releases.label(rel), release_id=rel["id"])
    else:
        conn.execute("UPDATE requests SET status = 'rejected', updated_at = now() WHERE id = %s", (req["id"],))
        alerts.emit(conn, "request.rejected_dba", request_id=req["id"], actor_id=user["id"], reason=body.reason)
    return next(x for x in views.decisions(conn, migration_id) if x["id"] == d["id"])


@router.post("/migrations/{migration_id}/check-runs", status_code=202)
def rerun_checks(migration_id: int, user=Depends(require_dba), conn: Connection = Depends(get_conn, scope="function")):
    """'Testar agora': o mesmo fluxo de sempre, do zero. Se o commit é o mais recente e não tem decisão de
    DBA, a requisição volta para `awaiting_checks` e o resultado do novo check vale para ela."""
    m = _migration_or_404(conn, migration_id, lock=True)
    if m["merged_at"] is not None:
        # Depois do merge, o arquivo já está na main: o runner o incluiria duas vezes (changeset duplicado), e o
        # check (pode entrar na main?) não tem mais o que responder.
        raise HTTPException(409, "Esta migration já foi mergeada" + (f" (versão {m['release_label']})" if m.get("release_label") else "") + "; os checks valem até "
                                 "o merge. Para mudar algo, reverta a versão ou crie uma requisição nova.")
    if conn.execute("SELECT 1 FROM check_runs WHERE migration_id = %s AND status IN ('queued', 'running')",
                    (migration_id,)).fetchone():
        raise HTTPException(409, "Já existe um check na fila ou rodando para este commit.")
    run_id = checks.enqueue(conn, migration_id, m["scope"], user["id"])[0]   # a rodada: um check por banco
    if m["is_latest_commit"] and not views.has_dba_decision(conn, migration_id):
        conn.execute("""UPDATE requests SET status = 'awaiting_checks', updated_at = now()
                        WHERE id = %s AND status IN ('awaiting_dba', 'rejected', 'awaiting_checks')""", (m["request_id"],))
    return views.check_run(conn, run_id)
