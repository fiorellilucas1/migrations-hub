"""Montagem das respostas de migration, check_run e decisão, usada pelas rotas de requisições, migrations e fila."""
from __future__ import annotations

from typing import Any

from psycopg import Connection

MIGRATION_COLUMNS = """m.id, m.request_id, m.changeset_id, m.file_path, m.scope, m.pr_url, m.commit_sha,
    m.version_number, m.merged_at, m.merge_commit_sha, m.created_at,
    m.id = (SELECT max(id) FROM migrations l WHERE l.request_id = m.request_id) AS is_latest_commit"""


def check_runs(conn: Connection, migration_id: int) -> list[dict[str, Any]]:
    return conn.execute(
        """SELECT id, migration_id, status, result, log, created_at, started_at, finished_at
           FROM check_runs WHERE migration_id = %s ORDER BY id DESC""", (migration_id,)).fetchall()


def decisions(conn: Connection, migration_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT d.id, d.migration_id, d.decision, d.origin, d.check_run_id, d.reason, d.created_at,
                  u.id AS user_id, u.github_login AS user_login, u.name AS user_name
           FROM decisions d LEFT JOIN users u ON u.id = d.user_id
           WHERE d.migration_id = %s ORDER BY d.id DESC""", (migration_id,)).fetchall()
    return [decision_out(d) for d in rows]


def decision_out(d: dict[str, Any]) -> dict[str, Any]:
    user_id, login, name = d.pop("user_id"), d.pop("user_login"), d.pop("user_name")
    d["user"] = {"id": user_id, "github_login": login, "name": name} if user_id else None
    return d


def latest_finished(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """O check mais recente que terminou com resultado (runs já vêm do mais novo para o mais antigo)."""
    return next((c for c in runs if c["result"]), None)


def migration_out(conn: Connection, m: dict[str, Any], *, runs: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Migration com o SQL e os avisos do último check que rodou."""
    runs = check_runs(conn, m["id"]) if runs is None else runs
    last = latest_finished(runs)
    out = dict(m)
    out["generated_sql"] = next((c["result"]["generated_sql"] for c in runs
                                 if c["result"] and c["result"].get("generated_sql")), None)
    out["warnings"] = (last["result"].get("warnings") or []) if last else []
    out["latest_check_status"] = runs[0]["status"] if runs else None
    return out


def load_migration(conn: Connection, migration_id: int, *, lock: bool = False) -> dict[str, Any] | None:
    return conn.execute(f"SELECT {MIGRATION_COLUMNS} FROM migrations m WHERE m.id = %s"
                        + (" FOR UPDATE OF m" if lock else ""), (migration_id,)).fetchone()


def has_dba_decision(conn: Connection, migration_id: int) -> bool:
    return conn.execute("SELECT 1 FROM decisions WHERE migration_id = %s AND origin = 'dba'",
                        (migration_id,)).fetchone() is not None
