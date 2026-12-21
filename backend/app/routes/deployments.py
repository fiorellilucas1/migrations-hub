"""Bancos de destino e deploys (Backend 4c).

- `GET /target-databases`: versão atual e quantas versões faltam em cada banco.
- `GET /version-matrix`: o estado de cada versão em cada banco (aplicada, pendente, rodando, falhou, não se aplica).
- `GET /target-databases/{id}/pending`: prévia do que um deploy até a versão N aplicaria, com o SQL que o
  check gerou para cada versão (o mesmo `update-sql` do changeset). A API não acessa o banco de destino.
- `GET /target-databases/{id}/deploy-progress`: o lote mais recente do banco, com o total e o feito por versão.
- `POST /deployments`: aplicar até a versão N num banco. Um `deployment` por versão, em `queued`; quem
  aplica é o deployer. Pede a permissão de deploy do ambiente do banco (`can_deploy_<env>`).
- `POST /target-databases/{id}/rollback`: voltar o banco até a versão N. Um `deployment` `rollback` por
  versão aplicada acima de N, da maior para a menor. Pede a mesma permissão do deploy. Não há trava por
  operação irreversível (a trava é na aprovação).

Uma versão vale para o banco se o escopo dela é `whitelabel` ou o cliente do banco. O deploy leva a versão de um
ambiente para o outro, na ordem de app/promotion.py (dev → stg → prod). Fora da ordem, o deploy dá 409; um DBA fura
com `override_reason`.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

from ..auth import current_user, require_deploy
from ..db import get_conn
from .. import alerts, promotion
from ..generation import SHARED, covers
from ..schemas import DeploymentCreate, RollbackCreate, TargetMove

router = APIRouter(tags=["deployments"])

# Versões mergeadas que valem para o banco e ainda não estão aplicadas nele.
PENDING_WHERE = """m.version_number IS NOT NULL
      AND m.scope IN ('whitelabel', %(client)s)
      AND NOT EXISTS (SELECT 1 FROM applied_migrations a
                      WHERE a.target_database_id = %(tdb)s AND a.migration_id = m.id)"""

# A posição na linha e a WL de que a versão do cliente precisa: a última whitelabel aprovada antes dela, com que o check
# a testou. É uma mínima segura (uma WL mais antiga pode bastar, mas ninguém testou).
MIN_WL = """(SELECT rn.number FROM releases rn WHERE rn.id = m.release_id) AS number,
                  CASE WHEN m.scope <> 'whitelabel' THEN
                    (SELECT coalesce(max(w.number), 0) FROM releases w JOIN migrations mw ON mw.release_id = w.id
                      WHERE w.scope = 'whitelabel' AND mw.version_number < m.version_number) END AS min_whitelabel"""

TARGET_SELECT = """
    SELECT t.id, t.client, t.environment, t.wave, t.is_active,
           (SELECT max(a.version_number) FROM applied_migrations a WHERE a.target_database_id = t.id) AS current_version,
           target_version(t.id) AS current_release,
           (SELECT count(*) FROM migrations m
            WHERE m.version_number IS NOT NULL
              AND m.scope IN ('whitelabel', t.client)
              AND NOT EXISTS (SELECT 1 FROM applied_migrations a
                              WHERE a.target_database_id = t.id AND a.migration_id = m.id)) AS pending_count,
           (SELECT c.status FROM drift_checks c WHERE c.target_database_id = t.id
            ORDER BY c.id DESC LIMIT 1) AS drift_status,
           (SELECT c.color FROM drift_checks c WHERE c.target_database_id = t.id AND c.status = 'done'
            ORDER BY c.id DESC LIMIT 1) AS drift_color
    FROM target_databases t
"""

DEPLOYMENT_SELECT = """
    SELECT d.id, d.migration_id, m.version_number, release_label(m.release_id) AS release_label, d.target_database_id, d.kind, d.status,
           d.liquibase_deployment_id, d.log, d.override_reason, d.created_at, d.started_at, d.finished_at,
           u.id AS user_id, u.github_login AS user_login, u.name AS user_name
    FROM deployments d
    JOIN migrations m ON m.id = d.migration_id
    JOIN users u ON u.id = d.executed_by
"""


def _deployment_out(d: dict[str, Any]) -> dict[str, Any]:
    d["executed_by"] = {"id": d.pop("user_id"), "github_login": d.pop("user_login"), "name": d.pop("user_name")}
    return d


def _target_or_404(conn: Connection, target_database_id: int, *, lock: bool = False) -> dict[str, Any]:
    t = conn.execute("SELECT id, client, environment, wave, is_active FROM target_databases WHERE id = %s"
                     + (" FOR UPDATE" if lock else ""), (target_database_id,)).fetchone()
    if t is None or not t["is_active"]:
        raise HTTPException(404, f"Banco de destino {target_database_id} não encontrado.")
    return t


def _pending(conn: Connection, t: dict[str, Any], to_version: int | None) -> list[dict[str, Any]]:
    extra = " AND m.version_number <= %(to)s" if to_version is not None else ""
    rows = conn.execute(
        """SELECT m.version_number, m.id AS migration_id, m.request_id, r.title, m.scope, m.file_path,
                  m.changeset_id, m.release_id, release_label(m.release_id) AS release_label,
                  """ + MIN_WL + """,
                  (SELECT c.result->>'generated_sql' FROM check_runs c
                   WHERE c.migration_id = m.id AND c.result->>'generated_sql' IS NOT NULL
                   ORDER BY c.id DESC LIMIT 1) AS generated_sql
           FROM migrations m JOIN requests r ON r.id = m.request_id
           WHERE """ + PENDING_WHERE + extra + " ORDER BY m.version_number",
        {"client": t["client"], "env": t["environment"], "tdb": t["id"], "to": to_version}).fetchall()
    targets, applied = promotion.load(conn)
    for r in rows:
        r["blocked_reason"] = promotion.blocked_reason(t, r["scope"], r["migration_id"], targets, applied)
    return rows


@router.get("/target-databases", tags=["versions"])
def list_target_databases(client: str | None = None, environment: str | None = None, user=Depends(current_user),
                          conn: Connection = Depends(get_conn, scope="function")):
    where, params = ["t.is_active"], []
    if client:
        where.append("t.client = %s"); params.append(client)
    if environment:
        where.append("t.environment = %s"); params.append(environment)
    rows = conn.execute(TARGET_SELECT + f" WHERE {' AND '.join(where)} ORDER BY t.client, array_position(ARRAY['dev', 'stg', 'prod'], t.environment), t.id",
                        params).fetchall()
    return {"items": rows}


@router.get("/target-databases/{target_database_id}/applied-migrations", tags=["versions"])
def list_applied_migrations(target_database_id: int, user=Depends(current_user),
                            conn: Connection = Depends(get_conn, scope="function")):
    _target_or_404(conn, target_database_id)
    rows = conn.execute(
        """SELECT a.migration_id, a.version_number, a.scope, a.applied_at, m.request_id, r.title,
                  m.release_id, release_label(m.release_id) AS release_label,
                  """ + MIN_WL + """,
                  (SELECT release_label(m2.release_id) FROM requests r2 JOIN migrations m2 ON m2.request_id = r2.id
                   WHERE r2.reverts_release_id = m.release_id AND m2.version_number IS NOT NULL
                   ORDER BY m2.version_number LIMIT 1) AS reverted_by_release,
                  (SELECT r2.id FROM requests r2 WHERE r2.reverts_release_id = m.release_id
                   AND r2.status <> 'rejected' ORDER BY r2.id DESC LIMIT 1) AS release_revert_request_id,
                  (SELECT m2.version_number FROM requests r2 JOIN migrations m2 ON m2.request_id = r2.id
                   WHERE r2.reverts_version = a.version_number AND m2.version_number IS NOT NULL
                   ORDER BY m2.version_number LIMIT 1) AS reverted_by,
                  (SELECT r2.id FROM requests r2 WHERE r2.reverts_version = a.version_number
                   AND r2.status <> 'rejected' ORDER BY r2.id DESC LIMIT 1) AS revert_request_id
           FROM applied_migrations a
           JOIN migrations m ON m.id = a.migration_id
           JOIN requests r ON r.id = m.request_id
           WHERE a.target_database_id = %s ORDER BY a.version_number DESC""",
        (target_database_id,)).fetchall()
    return {"items": rows}


@router.get("/target-databases/{target_database_id}/pending")
def pending_versions(target_database_id: int, to_version: int | None = Query(None, ge=1), user=Depends(current_user),
                     conn: Connection = Depends(get_conn, scope="function")):
    t = _target_or_404(conn, target_database_id)
    return {"items": _pending(conn, t, to_version)}


@router.get("/target-databases/{target_database_id}/deploy-progress")
def deploy_progress(target_database_id: int, user=Depends(current_user),
                    conn: Connection = Depends(get_conn, scope="function")):
    """O lote mais recente do banco (tudo o que um pedido de deploy ou rollback pôs na fila), somado por versão."""
    _target_or_404(conn, target_database_id)
    # As linhas de um lote nascem na mesma transação, então têm o mesmo created_at (now()).
    rows = conn.execute(
        """SELECT d.id, d.kind, d.status, m.request_id, r.title, m.release_id,
                  release_label(m.release_id) AS release_label
           FROM deployments d
           JOIN migrations m ON m.id = d.migration_id
           JOIN requests r ON r.id = m.request_id
           WHERE d.target_database_id = %(t)s
             AND d.created_at = (SELECT l.created_at FROM deployments l WHERE l.target_database_id = %(t)s
                                 ORDER BY l.id DESC LIMIT 1)
           ORDER BY d.id""", {"t": target_database_id}).fetchall()
    return {"progress": _progress(rows) if rows else None}


def _progress(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Resume as linhas de um lote, na ordem em que rodam."""
    def first(*statuses: str) -> dict[str, Any] | None:
        return next((r for r in rows if r["status"] in statuses), None)

    done = sum(r["status"] == "succeeded" for r in rows)
    if stopped := first("failed", "canceled"):
        status, current = "failed", first("failed") or stopped
    elif waiting := first("running", "queued"):
        # Entre uma requisição e outra nenhuma está `running`: o lote continua rodando, e a atual é a próxima.
        started = done > 0 or waiting["status"] == "running"
        status, current = ("running", waiting) if started else ("queued", None)
    else:
        status, current = "succeeded", None
    releases: dict[int | None, dict[str, Any]] = {}
    for r in rows:
        g = releases.setdefault(r["release_id"], {"release_id": r["release_id"], "release_label": r["release_label"],
                                                  "total": 0, "done": 0})
        g["total"] += 1
        g["done"] += r["status"] == "succeeded"
    # Um lote pode desfazer e depois aplicar: o tipo é o do que está rodando agora.
    return {"kind": (current or rows[-1])["kind"], "status": status, "total": len(rows), "done": done,
            "releases": list(releases.values()),
            "current": current and {"deployment_id": current["id"], "request_id": current["request_id"],
                                    "title": current["title"], "release_id": current["release_id"],
                                    "release_label": current["release_label"]}}


MATRIX_STATES = ("applied", "pending", "blocked", "running", "failed", "not_applicable")


@router.get("/version-matrix", tags=["versions"])
def version_matrix(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """Estado de cada versão em cada banco ativo. Da maior versão para a menor.

    Por banco e versão: `not_applicable` (versão de outro banco ou de outro ambiente), `applied` (view `applied_migrations`),
    `running` (último deploy da versão no banco na fila ou rodando), `failed` (último deploy falhou e a versão
    não está aplicada), `blocked` (pendente, mas fora da ordem de promoção; `reason` diz o que falta) ou `pending`.
    """
    versions = conn.execute(
        """SELECT m.version_number, m.id AS migration_id, m.request_id, r.title, m.scope,
                  m.release_id, release_label(m.release_id) AS release_label
           FROM migrations m JOIN requests r ON r.id = m.request_id
           WHERE m.version_number IS NOT NULL ORDER BY m.version_number DESC""").fetchall()
    targets = conn.execute(TARGET_SELECT + " WHERE t.is_active ORDER BY t.client, array_position(ARRAY['dev', 'stg', 'prod'], t.environment), t.id").fetchall()
    applied = {(a["target_database_id"], a["migration_id"])
               for a in conn.execute("SELECT target_database_id, migration_id FROM applied_migrations")}
    last = {(d["target_database_id"], d["migration_id"]): d["status"] for d in conn.execute(
        """SELECT DISTINCT ON (target_database_id, migration_id) target_database_id, migration_id, status
           FROM deployments ORDER BY target_database_id, migration_id, id DESC""")}

    def cell(t: dict[str, Any], v: dict[str, Any]) -> dict[str, Any]:
        key = (t["id"], v["migration_id"])
        out: dict[str, Any] = {"version_number": v["version_number"], "state": "pending", "reason": None}
        if not covers(v["scope"], t["client"]):
            out["state"] = "not_applicable"
        elif last.get(key) in ("queued", "running"):
            out["state"] = "running"
        elif key in applied:
            out["state"] = "applied"
        elif last.get(key) == "failed":
            out["state"] = "failed"
        else:
            out["reason"] = promotion.blocked_reason(t, v["scope"], v["migration_id"], targets, applied)
            out["state"] = "blocked" if out["reason"] else "pending"
        return out

    for t in targets:
        t["cells"] = [cell(t, v) for v in versions]
    return {"versions": versions, "targets": targets}


@router.post("/deployments", status_code=202)
def create_deployments(body: DeploymentCreate, user=Depends(current_user),
                       conn: Connection = Depends(get_conn, scope="function")):
    t = _target_or_404(conn, body.target_database_id, lock=True)  # o lock serializa dois POSTs no mesmo banco
    require_deploy(user, t["environment"])
    if conn.execute("SELECT 1 FROM migrations WHERE version_number = %s", (body.to_version,)).fetchone() is None:
        raise HTTPException(409, f"A versão {body.to_version} não existe (nenhuma migration mergeada com esse número).")
    _no_deploy_running(conn, t["id"])
    pending = _pending(conn, t, body.to_version)
    if not pending:
        raise HTTPException(409, f"Nada pendente neste banco até a versão {body.to_version}.")
    reason = _check_order(pending, body.override_reason, user)
    ids = [conn.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by, override_reason)
                           VALUES (%s, %s, 'apply', %s, %s) RETURNING id""",
                        (p["migration_id"], t["id"], user["id"], reason if p["blocked_reason"] else None)
                        ).fetchone()["id"] for p in pending]
    alerts.emit(conn, "deploy.queued", deployment_id=ids[0], target_database_id=t["id"], actor_id=user["id"],
                count=len(ids), versions=[p["version_number"] for p in pending], releases=_labels(pending), reason=reason)
    return _deployments_out(conn, ids)


def _check_order(pending: list[dict[str, Any]], override_reason: str | None, user: dict[str, Any]) -> str | None:
    """A ordem dev → stg → prod: 409 com o que falta, a menos que um DBA mande o motivo. Devolve o motivo, se valeu."""
    blocked = [p for p in pending if p["blocked_reason"]]
    if not blocked:
        return None
    if override_reason is None:
        raise HTTPException(409, "Fora da ordem de promoção: " + " | ".join(
            f"{p['release_label'] or 'v' + str(p['version_number'])}: {p['blocked_reason']}" for p in blocked)
            + ". Aplique antes onde falta ou, se for DBA, fure a ordem com um motivo (override_reason).")
    if user["role"] != "dba":
        raise HTTPException(403, "Só DBA fura a ordem de promoção.")
    return override_reason


def _labels(rows: list[dict[str, Any]]) -> list[str]:
    """As versões (rótulo) das linhas, sem repetir, na ordem; sem versão, o número da requisição."""
    out: list[str] = []
    for r in rows:
        lab = r.get("release_label") or f"#{r.get('request_id') or r['migration_id']}"
        if lab not in out:
            out.append(lab)
    return out


def _deployments_out(conn: Connection, ids: list[int]) -> dict[str, Any]:
    rows = conn.execute(DEPLOYMENT_SELECT + " WHERE d.id = ANY(%s) ORDER BY d.id", (ids,)).fetchall()
    return {"items": [_deployment_out(r) for r in rows]}


def _no_deploy_running(conn: Connection, target_database_id: int) -> None:
    if conn.execute("SELECT 1 FROM deployments WHERE target_database_id = %s AND status IN ('queued', 'running')",
                    (target_database_id,)).fetchone():
        raise HTTPException(409, "Já existe um deploy na fila ou rodando neste banco.")


@router.post("/target-databases/{target_database_id}/rollback", status_code=202)
def rollback_target_database(target_database_id: int, body: RollbackCreate, user=Depends(current_user),
                             conn: Connection = Depends(get_conn, scope="function")):
    t = _target_or_404(conn, target_database_id, lock=True)
    require_deploy(user, t["environment"])
    _no_deploy_running(conn, t["id"])
    applied = conn.execute("""SELECT a.migration_id, a.version_number, m.release_id,
                                     release_label(m.release_id) AS release_label
                              FROM applied_migrations a JOIN migrations m ON m.id = a.migration_id
                              WHERE a.target_database_id = %s ORDER BY a.version_number DESC""", (t["id"],)).fetchall()
    undo = [a for a in applied if a["version_number"] > body.to_version]
    if not undo:
        current = applied[0]["version_number"] if applied else 0
        raise HTTPException(409, f"O banco está na versão {current}; não há nada acima da versão {body.to_version} para desfazer.")
    ids = [conn.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by)
                           VALUES (%s, %s, 'rollback', %s) RETURNING id""",
                        (a["migration_id"], t["id"], user["id"])).fetchone()["id"] for a in undo]
    alerts.emit(conn, "deploy.queued", deployment_id=ids[0], target_database_id=t["id"], actor_id=user["id"],
                count=len(ids), versions=[a["version_number"] for a in undo], releases=_labels(undo))
    return _deployments_out(conn, ids)


@router.post("/target-databases/{target_database_id}/move", status_code=202)
def move_target_database(target_database_id: int, body: TargetMove, user=Depends(current_user),
                         conn: Connection = Depends(get_conn, scope="function")):
    """Leva o banco para o par WL.X pedido, subindo ou descendo cada linha. Primeiro desfaz o que passou do destino, na
    ordem inversa da que entrou neste banco; depois aplica o que falta, na ordem de aprovação."""
    t = _target_or_404(conn, target_database_id, lock=True)
    require_deploy(user, t["environment"])
    _no_deploy_running(conn, t["id"])
    # A linha whitelabel por último: no banco do próprio whitelabel as duas chaves são a mesma, e vale o `whitelabel`.
    goal = {t["client"]: body.client, SHARED: body.whitelabel}
    versions = conn.execute(
        """SELECT m.id AS migration_id, m.scope, m.version_number, m.request_id, release_label(m.release_id) AS release_label,
                  """ + MIN_WL + """, a.applied_at
             FROM migrations m LEFT JOIN applied_migrations a ON a.migration_id = m.id AND a.target_database_id = %s
            WHERE m.release_id IS NOT NULL AND m.scope IN ('whitelabel', %s) ORDER BY m.version_number""",
        (t["id"], t["client"])).fetchall()
    for scope, n in goal.items():
        last = max((v["number"] for v in versions if v["scope"] == scope), default=0)
        if n > last:
            raise HTTPException(409, f"A linha {scope} só vai até a {last}.")
    keep = [v for v in versions if v["number"] <= goal[v["scope"]]]
    for v in keep:
        if v["scope"] != SHARED and v["min_whitelabel"] > body.whitelabel:
            raise HTTPException(409, f"A {v['release_label']} precisa da WL {v['min_whitelabel']}.")
    wanted = {v["migration_id"] for v in keep}
    undo = sorted((v for v in versions if v["applied_at"] is not None and v["migration_id"] not in wanted),
                  key=lambda v: (v["applied_at"], v["version_number"]), reverse=True)
    add = [p for p in _pending(conn, t, None) if p["migration_id"] in wanted]
    if not undo and not add:
        raise HTTPException(409, "O banco já está nesta versão.")
    reason = _check_order(add, body.override_reason, user)
    ids: list[int] = []
    for kind, rows in (("rollback", undo), ("apply", add)):
        group = [conn.execute("""INSERT INTO deployments (migration_id, target_database_id, kind, executed_by, override_reason)
                                 VALUES (%s, %s, %s, %s, %s) RETURNING id""",
                              (v["migration_id"], t["id"], kind, user["id"], reason if v.get("blocked_reason") else None)
                              ).fetchone()["id"] for v in rows]
        if group:
            alerts.emit(conn, "deploy.queued", deployment_id=group[0], target_database_id=t["id"], actor_id=user["id"],
                        count=len(group), versions=[v["version_number"] for v in rows], releases=_labels(rows),
                        reason=reason if kind == "apply" else None)
        ids += group
    return _deployments_out(conn, ids)


@router.get("/deployments")
def list_deployments(target_database_id: int | None = None, version_number: int | None = None,
                     status: str | None = None, limit: int = Query(25, ge=1, le=100), cursor: str | None = None,
                     user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """Do mais novo para o mais antigo. `cursor` é o id do último deploy da página anterior."""
    where, params = ["true"], []
    for col, val in (("d.target_database_id", target_database_id), ("m.version_number", version_number),
                     ("d.status", status)):
        if val is not None:
            where.append(f"{col} = %s"); params.append(val)
    if cursor:
        if not cursor.isdigit():
            raise HTTPException(400, "cursor inválido")
        where.append("d.id < %s"); params.append(int(cursor))
    rows = conn.execute(DEPLOYMENT_SELECT + f" WHERE {' AND '.join(where)} ORDER BY d.id DESC LIMIT %s",
                        (*params, limit + 1)).fetchall()
    page = rows[:limit]
    return {"items": [_deployment_out(r) for r in page],
            "next_cursor": str(page[-1]["id"]) if len(rows) > limit else None}


@router.get("/deployments/{deployment_id}")
def get_deployment(deployment_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    row = conn.execute(DEPLOYMENT_SELECT + " WHERE d.id = %s", (deployment_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Deploy {deployment_id} não encontrado.")
    return _deployment_out(row)
