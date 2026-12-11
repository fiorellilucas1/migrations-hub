"""Drift de um banco de destino: a última comparação com o esperado e o pedido de comparar agora.

- `GET /target-databases/{id}/drift`: a última comparação (com itens, SQL de volta e motivos) e o histórico.
- `POST /target-databases/{id}/drift`: põe uma comparação na fila (202). Quem compara é o deployer, quando a fila de
  deploys do banco está vazia. Pede a permissão de deploy do ambiente do banco ou `can_approve` (DBA).

Correção (amarelo): o deployer abre sozinho uma correção só para o banco.
- `GET /drift-fixes`: correções por status (padrão: as que esperam o DBA), para a Fila do DBA.
- `POST /drift-fixes/{id}/decision`: o DBA (`can_approve`) aprova ou recusa (com motivo). Aprovada, o deployer
  compara de novo e roda o SQL de volta no banco se ele ainda for o mesmo.

Manter (amarelo ou vermelho): `POST /target-databases/{id}/drift/keep` (DBA) cria uma requisição no modo SQL com o
que leva o esperado até o banco. Ela vira versão normal (todos os bancos do escopo); no banco do drift, o deploy só
registra o changeset (changelog-sync). A correção que esperava o DBA é recusada com o número da requisição.

A comparação diária entra sozinha (HUB_DRIFT_INTERVAL_HOURS no deployer). A API não acessa o banco de destino.
"""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg import Connection, errors
from psycopg.types.json import Jsonb

from .. import alerts
from ..auth import current_user
from ..db import get_conn
from .. import drift
from ..schemas import DriftFixDecision, DriftKeep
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
    return {"latest": _out(latest) if latest else None, "history": history, "fix": _fix_out(fix) if fix else None,
            "keep_request": _keep_request(conn, target_database_id)}


# Requisição de manter o drift deste banco ainda sem efeito nele: não recusada e não aplicada (sincronizada) no banco.
KEEP_OPEN = """SELECT r.id, r.title, r.status FROM requests r
                WHERE r.keeps_drift_target_id = %(t)s AND r.status <> 'rejected'
                  AND NOT EXISTS (SELECT 1 FROM migrations m JOIN applied_migrations a ON a.migration_id = m.id
                                  WHERE m.request_id = r.id AND a.target_database_id = %(t)s)
                ORDER BY r.id DESC LIMIT 1"""


def _keep_request(conn: Connection, target_database_id: int) -> dict | None:
    return conn.execute(KEEP_OPEN, {"t": target_database_id}).fetchone()


@router.post("/target-databases/{target_database_id}/drift/keep", status_code=201)
def keep_drift(target_database_id: int, body: DriftKeep, request: Request, user=Depends(current_user),
               conn: Connection = Depends(get_conn, scope="function")):
    """Manter no banco o que mudou fora do hub: cria uma requisição no modo SQL com o SQL que leva o esperado até o
    banco (`accept_sql` de cada item) e, como rollback, o que volta ao esperado. Escopo: o cliente do banco."""
    from .requests import _apply_generation, _detail, _load, jira_link
    if not user.get("can_approve"):
        raise HTTPException(403, "Só DBA com permissão de aprovar (can_approve) decide o que fazer com o drift.")
    t = conn.execute("SELECT id, client, environment, is_active FROM target_databases WHERE id = %s FOR UPDATE",
                     (target_database_id,)).fetchone()
    if t is None or not t["is_active"]:
        raise HTTPException(404, f"Banco de destino {target_database_id} não encontrado.")
    keep = _keep_request(conn, target_database_id)
    if keep:
        raise HTTPException(409, f"O drift deste banco já está sendo mantido pela requisição #{keep['id']}.")
    check = conn.execute("""SELECT id, status, color, items FROM drift_checks WHERE target_database_id = %s
                            ORDER BY id DESC LIMIT 1""", (target_database_id,)).fetchone()
    if check is None or check["status"] != "done" or not check["items"]:
        raise HTTPException(409, "Não há drift na última comparação deste banco para manter.")
    if any("accept_sql" not in it for it in check["items"]):
        raise HTTPException(409, "Esta comparação é de antes de o hub guardar o SQL para manter. "
                                 "Clique em Verificar agora e tente de novo.")
    items = [SimpleNamespace(**{k: it.get(k) for k in ("object_key", "object_type", "kind", "accept_sql", "revert_sql")})
             for it in check["items"]]
    keep_sql, back_sql = drift.script(items, "accept"), drift.script(items, "revert")
    if keep_sql.unsupported:
        raise HTTPException(409, "O hub não gera o SQL para manter: " + ", ".join(keep_sql.unsupported)
                                 + ". Crie a requisição à mão, no modo SQL.")
    if not back_sql.sql or back_sql.unsupported:
        raise HTTPException(409, "O hub não gera o SQL de volta (o rollback) para: " + ", ".join(back_sql.unsupported)
                                 + ". Crie a requisição à mão, no modo SQL.")
    jira_issue = jira_link(request.app, user, body.jira_issue)
    keys = [it.object_key for it in items]
    title = f"Mantém o drift de {t['client']}/{t['environment']}: " + ", ".join(keys[:3]) + (f" e mais {len(keys) - 3}" if len(keys) > 3 else "")
    new_id = conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input, created_via, jira_issue_key, jira_issue_summary,
                                 keeps_drift_target_id, keeps_drift_check_id)
           VALUES (%s, %s, 'sql', %s, %s, 'web', %s, %s, %s, %s) RETURNING id""",
        (user["id"], title[:200], t["client"], Jsonb({"sql": keep_sql.sql, "rollback_sql": back_sql.sql}),
         jira_issue["key"] if jira_issue else None, jira_issue["summary"] if jira_issue else None,
         target_database_id, check["id"])).fetchone()["id"]
    conn.execute("""UPDATE drift_fixes SET status = 'rejected', decided_by = %s, decided_at = now(), finished_at = now(),
                           reason = %s
                    WHERE target_database_id = %s AND status = 'awaiting_dba'""",
                 (user["id"], f"Mantido no banco: requisição #{new_id}.", target_database_id))
    return _detail(conn, _apply_generation(conn, _load(conn, new_id), "request.created", user["id"]))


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
