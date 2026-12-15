"""Montagem das respostas de migration, check_run e decisão, usada pelas rotas de requisições, migrations e fila."""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from . import releases

MIGRATION_COLUMNS = """m.id, m.request_id, m.changeset_id, m.file_path, m.scope, m.pr_url, m.commit_sha,
    m.version_number, m.merged_at, m.merge_commit_sha, m.created_at, m.release_id,
    release_label(m.release_id) AS release_label,
    (SELECT rl.closed_at FROM releases rl WHERE rl.id = m.release_id) AS release_closed_at,
    m.id = (SELECT max(id) FROM migrations l WHERE l.request_id = m.request_id) AS is_latest_commit"""


# Em awaiting_dba mas fora da Fila do DBA (view `dba_queue`): sendo testada de novo (o recheck depois de um merge).
# Conta e filtra como em checks; `r` é a requisição.
RETESTING = "(r.status = 'awaiting_dba' AND NOT EXISTS (SELECT 1 FROM dba_queue dq WHERE dq.request_id = r.id))"


CHECK_RUN_SELECT = """SELECT c.id, c.migration_id, c.scope, c.batch, c.status, c.result, c.progress, c.log, c.created_at, c.started_at,
                              c.finished_at, u.id AS user_id, u.github_login AS user_login, u.name AS user_name
                       FROM check_runs c LEFT JOIN users u ON u.id = c.requested_by"""


def check_run_out(c: dict[str, Any]) -> dict[str, Any]:
    """`requested_by`: quem disparou pelo "testar agora"; nulo quando foi o fluxo automático."""
    user_id, login, name = c.pop("user_id"), c.pop("user_login"), c.pop("user_name")
    c["requested_by"] = {"id": user_id, "github_login": login, "name": name} if user_id else None
    return c


def check_runs(conn: Connection, migration_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(CHECK_RUN_SELECT + " WHERE c.migration_id = %s ORDER BY c.id DESC",
                        (migration_id,)).fetchall()
    return [check_run_out(c) for c in rows]


def check_run(conn: Connection, run_id: int) -> dict[str, Any]:
    return check_run_out(conn.execute(CHECK_RUN_SELECT + " WHERE c.id = %s", (run_id,)).fetchone())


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
    out["latest_check_status"] = batch_status(runs)
    out["check_outdated"] = check_outdated(conn, m, last)
    return out


def batch_status(runs: list[dict[str, Any]]) -> str | None:
    """O estado da rodada mais recente (um check por banco), como `check_batch_status` no banco do hub."""
    if not runs:
        return None
    last = max(r["batch"] for r in runs)
    st = [r["status"] for r in runs if r["batch"] == last]
    if all(x == "queued" for x in st):
        return "queued"
    for state in ("running", "failed", "error"):
        if state in st or (state == "running" and "queued" in st):
            return state
    return "succeeded"


def check_outdated(conn: Connection, m: dict[str, Any], last: dict[str, Any] | None) -> bool:
    """O último check rodou sobre outra base: depois dele, a `main` do escopo ou a versão aberta da demanda mudou (ou a
    requisição trocou de demanda). Check sem base guardada é de antes desta regra: conta como desatualizado."""
    if m["merged_at"] is not None or last is None or last["status"] == "error":
        return False
    return last["result"].get("base") != releases.check_base(conn, m["request_id"])


def load_migration(conn: Connection, migration_id: int, *, lock: bool = False) -> dict[str, Any] | None:
    return conn.execute(f"SELECT {MIGRATION_COLUMNS} FROM migrations m WHERE m.id = %s"
                        + (" FOR UPDATE OF m" if lock else ""), (migration_id,)).fetchone()


def has_dba_decision(conn: Connection, migration_id: int) -> bool:
    return conn.execute("SELECT 1 FROM decisions WHERE migration_id = %s AND origin = 'dba'",
                        (migration_id,)).fetchone() is not None
