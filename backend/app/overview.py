"""A home: em que etapa está cada coisa, o que espera por quem abriu, os bancos e o que aconteceu há pouco.

Tudo aqui já existe nas outras telas; a home só junta numa consulta, sem gravar nada. As regras de quem pode o quê são
as mesmas das rotas que fazem a ação (decidir, fechar versão, deploy).
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from . import promotion
from .drift_keep import keep_request
from .generation import SHARED
from .views import RETESTING

WAITING_MAX = 12
MINE_MAX = 6
EVENTS_MAX = 6
# Reprovada há mais tempo que isso e nunca corrigida: foi abandonada, não é mais "esperando você".
REJECTED_DAYS = 30

IN_CHECKS = ("awaiting_publish", "awaiting_checks", "checking")


def counts(conn: Connection, requester_id: int | None = None) -> dict[str, int]:
    """Quantas requisições há em cada status, como a pessoa vê: `awaiting_dba` é a Fila do DBA (a view `dba_queue`),
    e a awaiting_dba que está sendo testada de novo conta em `checking`. Assim o menu, a home, a lista e a fila dão o
    mesmo número, e a soma continua sendo o total de requisições."""
    where, params = ("WHERE r.requester_id = %s", (requester_id,)) if requester_id else ("", ())
    return {r["status"]: r["n"] for r in conn.execute(
        f"""SELECT CASE WHEN r.status = 'awaiting_dba' AND q.request_id IS NULL THEN 'checking' ELSE r.status END AS status,
                   count(*) AS n
            FROM requests r LEFT JOIN dba_queue q ON q.request_id = r.id {where} GROUP BY 1""", params).fetchall()}


def _deployable(conn: Connection) -> dict[int, list[str]]:
    """Banco → as versões que já podem ir para ele agora (pendentes e na ordem dev → stg → prod)."""
    targets, applied = promotion.load(conn)
    versions = conn.execute("""SELECT id, scope, release_label(release_id) AS label, version_number FROM migrations
                               WHERE version_number IS NOT NULL ORDER BY version_number""").fetchall()
    out: dict[int, list[str]] = {}
    for t in targets:
        for m in versions:
            if m["scope"] not in (SHARED, t["client"]) or (t["id"], m["id"]) in applied:
                continue
            if promotion.blocked_reason(t, m["scope"], m["id"], targets, applied) is None:
                label = m["label"] or f"v{m['version_number']}"
                if label not in out.setdefault(t["id"], []):
                    out[t["id"]].append(label)
    return out


def _waiting(conn: Connection, user: dict[str, Any], targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """O que só anda se esta pessoa agir, do que mais trava os outros para o que menos trava."""
    out: list[dict[str, Any]] = []

    def add(kind: str, title: str, since: Any, **more: Any) -> None:
        out.append({"kind": kind, "title": title, "since": since, "request_id": None, "target_database_id": None,
                    "jira_key": None, "who": None, "irreversible": False, "count": None, "versions": [], **more})

    for r in conn.execute(
            """SELECT id, title, status, updated_at FROM requests
               WHERE requester_id = %s AND status IN ('rejected', 'generation_failed')
                 AND updated_at > now() - make_interval(days => %s) ORDER BY updated_at DESC""",
            (user["id"], REJECTED_DAYS)).fetchall():
        add("fix_request", r["title"], r["updated_at"], request_id=r["id"])

    if user["role"] == "dba" and user["can_approve"]:
        for r in conn.execute(
                """SELECT r.id, r.title, u.github_login AS who, q.since,
                          coalesce((SELECT c.result->'warnings' @> '[{"rule": "irreversible"}]' FROM check_runs c
                                    WHERE c.migration_id = q.migration_id AND c.result IS NOT NULL ORDER BY c.id DESC LIMIT 1),
                                   false) AS irreversible
                   FROM dba_queue q JOIN requests r ON r.id = q.request_id JOIN users u ON u.id = r.requester_id
                   WHERE (r.requester_id <> %s OR %s)   -- a própria não espera por quem não pode aprovar a própria
                   ORDER BY q.since, r.id""", (user["id"], bool(user["can_self_approve"]))).fetchall():
            add("review", r["title"], r["since"], request_id=r["id"], who=r["who"], irreversible=r["irreversible"])
        for f in conn.execute(
                """SELECT t.id, t.client || '/' || t.environment AS name, f.created_at FROM drift_fixes f
                   JOIN target_databases t ON t.id = f.target_database_id
                   WHERE f.status = 'awaiting_dba' AND t.is_active ORDER BY f.id""").fetchall():
            if not keep_request(conn, f["id"]):
                add("drift_fix", f["name"], f["created_at"], target_database_id=f["id"])

        # Aprovada antes de a aprovação já pôr na versão: falta terminar.
        for r in conn.execute("SELECT id, title, updated_at FROM requests WHERE status = 'approved' ORDER BY updated_at, id"
                              ).fetchall():
            add("merge", r["title"], r["updated_at"], request_id=r["id"])

    if user["can_merge"]:
        for r in conn.execute(
                """SELECT r.jira_key, r.jira_summary, count(*) AS n, min(m.merged_at) AS since FROM releases r
                   JOIN migrations m ON m.release_id = r.id AND m.merged_at IS NOT NULL
                   WHERE r.status = 'open' GROUP BY r.id ORDER BY since""").fetchall():
            add("close_release", r["jira_summary"] or r["jira_key"] or "", r["since"], jira_key=r["jira_key"], count=r["n"])

    if any(user[f"can_deploy_{e}"] for e in ("dev", "stg", "prod")):
        ready = _deployable(conn)
        for t in targets:
            if user[f"can_deploy_{t['environment']}"] and ready.get(t["id"]):
                add("deploy", f"{t['client']}/{t['environment']}", None, target_database_id=t["id"], versions=ready[t["id"]])
    return out


def _mine(conn: Connection, user: dict[str, Any]) -> list[dict[str, Any]]:
    """As últimas requisições da pessoa; na mergeada com versão, em quantos bancos ela ainda falta."""
    return conn.execute(
        f"""SELECT r.id, r.title, r.status, {RETESTING} AS retesting, r.updated_at, release_label(m.release_id) AS release_label,
                  CASE WHEN m.version_number IS NOT NULL THEN
                    (SELECT count(*) FROM target_databases t WHERE t.is_active AND m.scope IN ('whitelabel', t.client)
                       AND NOT EXISTS (SELECT 1 FROM applied_migrations a
                                       WHERE a.target_database_id = t.id AND a.migration_id = m.id)) END AS missing_targets
           FROM requests r LEFT JOIN migrations m ON m.request_id = r.id AND m.merged_at IS NOT NULL
           WHERE r.requester_id = %s ORDER BY r.updated_at DESC, r.id DESC LIMIT %s""", (user["id"], MINE_MAX)).fetchall()


def _events(conn: Connection) -> list[dict[str, Any]]:
    """O que terminou há pouco: deploys (um por versão e banco), versões fechadas e decisões."""
    return conn.execute(
        """SELECT * FROM (
             (SELECT CASE WHEN d.status = 'failed' THEN 'deploy_failed' WHEN d.kind = 'rollback' THEN 'rolled_back'
                          ELSE 'deployed' END AS kind,
                     coalesce(release_label(m.release_id), 'v' || m.version_number) || ' em ' || t.client || '/' || t.environment AS title,
                     u.github_login AS who, max(d.finished_at) AS at, NULL::bigint AS request_id, t.id AS target_database_id
              FROM deployments d JOIN migrations m ON m.id = d.migration_id JOIN users u ON u.id = d.executed_by
              JOIN target_databases t ON t.id = d.target_database_id
              WHERE d.status IN ('succeeded', 'failed') AND d.finished_at IS NOT NULL
              GROUP BY 1, 2, 3, t.id ORDER BY at DESC LIMIT %(n)s)
             UNION ALL
             (SELECT 'release_closed', 'Versão ' || release_label(r.id), u.github_login, r.closed_at, NULL::bigint, NULL::bigint
              FROM releases r LEFT JOIN users u ON u.id = r.closed_by
              WHERE r.status = 'closed' AND r.jira_key IS NOT NULL AND r.closed_at IS NOT NULL
              ORDER BY r.closed_at DESC LIMIT %(n)s)
             UNION ALL
             (SELECT d.decision, r.title, u.github_login, d.created_at, r.id, NULL FROM decisions d
              JOIN migrations m ON m.id = d.migration_id JOIN requests r ON r.id = m.request_id
              LEFT JOIN users u ON u.id = d.user_id ORDER BY d.id DESC LIMIT %(n)s)
           ) e ORDER BY at DESC LIMIT %(n)s""", {"n": EVENTS_MAX}).fetchall()


def build(conn: Connection, user: dict[str, Any], targets: list[dict[str, Any]]) -> dict[str, Any]:
    """`targets`: os bancos como em GET /target-databases."""
    by_status = counts(conn)
    open_ = conn.execute("""SELECT count(*) AS requests, count(DISTINCT m.release_id) AS releases FROM migrations m
                            JOIN releases r ON r.id = m.release_id WHERE m.merged_at IS NOT NULL AND r.status <> 'closed'"""
                         ).fetchone()
    oldest = conn.execute("SELECT min(since) AS at FROM dba_queue").fetchone()["at"]
    waiting = _waiting(conn, user, targets)
    return {
        "stages": {
            "in_checks": sum(by_status.get(s, 0) for s in IN_CHECKS),
            "awaiting_dba": by_status.get("awaiting_dba", 0),
            "oldest_awaiting_dba": oldest,
            "approved": by_status.get("approved", 0),
            "open_requests": open_["requests"],
            "open_releases": open_["releases"],
            "pending_deploys": sum(t["pending_count"] for t in targets),
            "pending_targets": sum(1 for t in targets if t["pending_count"]),
        },
        "waiting": waiting[:WAITING_MAX],
        "waiting_total": len(waiting),
        "mine": _mine(conn, user),
        "targets": targets,
        "events": _events(conn),
    }
