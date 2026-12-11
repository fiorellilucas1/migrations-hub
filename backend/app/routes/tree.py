"""Árvore do Git: cada requisição com commit vira uma branch, com os commits, o check de cada um e o merge.

Lido do banco do hub (migrations, check_runs, decisions, applied_migrations), não do `git log`: o hub grava cada
commit e cada merge que faz, e assim a tela funciona igual com o Git local ou com o GitHub.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from psycopg import Connection

from ..auth import current_user
from ..db import get_conn
from .deployments import TARGET_SELECT

router = APIRouter(tags=["versions"])

BRANCHES = """
    SELECT r.id AS request_id, r.title, r.status, r.scope, r.branch, r.reverts_version, r.reverts_release_id,
           release_label(r.reverts_release_id) AS reverts_release_label,
           u.github_login AS requester_login,
           mv.version_number, mv.merge_commit_sha, mv.merged_at, mv.id AS merged_migration_id,
           mv.release_id, release_label(mv.release_id) AS release_label, rl.jira_key AS release_jira_key,
           coalesce(mv.file_path, ml.file_path) AS file_path,
           (SELECT m2.version_number FROM requests r2 JOIN migrations m2 ON m2.request_id = r2.id
            WHERE r2.reverts_version = mv.version_number AND m2.version_number IS NOT NULL
            ORDER BY m2.version_number LIMIT 1) AS reverted_by_version,
           (SELECT release_label(m2.release_id) FROM requests r2 JOIN migrations m2 ON m2.request_id = r2.id
            WHERE r2.reverts_release_id = mv.release_id AND m2.version_number IS NOT NULL
            ORDER BY m2.version_number LIMIT 1) AS reverted_by_release,
           (SELECT ud.github_login FROM decisions d JOIN users ud ON ud.id = d.user_id
            WHERE d.migration_id = coalesce(mv.id, ml.id) AND d.origin = 'dba' AND d.decision = 'approved'
            ORDER BY d.id DESC LIMIT 1) AS approved_by,
           ml.created_at AS last_commit_at
    FROM requests r
    JOIN users u ON u.id = r.requester_id
    JOIN LATERAL (SELECT * FROM migrations m WHERE m.request_id = r.id ORDER BY m.id DESC LIMIT 1) ml ON true
    LEFT JOIN migrations mv ON mv.request_id = r.id AND mv.merged_at IS NOT NULL
    LEFT JOIN releases rl ON rl.id = mv.release_id
    ORDER BY mv.merged_at IS NOT NULL, mv.merged_at DESC, ml.created_at DESC
"""

COMMITS = """
    SELECT m.request_id, m.id AS migration_id, m.commit_sha, m.created_at, check_batch_status(m.id) AS check_status,
           coalesce(jsonb_array_length(c.result -> 'lint'), 0) AS lint_findings
    FROM migrations m
    LEFT JOIN LATERAL (SELECT result FROM check_runs cr WHERE cr.migration_id = m.id AND cr.result IS NOT NULL
                       ORDER BY cr.id DESC LIMIT 1) c ON true
    ORDER BY m.id DESC
"""


@router.get("/git-tree")
def git_tree(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    """As branches abertas (mais recente primeiro) e depois as mergeadas (do merge mais recente para o mais antigo), cada uma
    com os commits (mais recente primeiro) e o último check de cada commit; os bancos ativos com a versão atual."""
    commits: dict[int, list[dict[str, Any]]] = {}
    for c in conn.execute(COMMITS).fetchall():
        commits.setdefault(c.pop("request_id"), []).append(c)
    applied: dict[int, list[int]] = {}
    for a in conn.execute("SELECT migration_id, target_database_id FROM applied_migrations").fetchall():
        applied.setdefault(a["migration_id"], []).append(a["target_database_id"])

    branches = []
    for b in conn.execute(BRANCHES).fetchall():
        mid = b.pop("merged_migration_id")
        b.pop("last_commit_at")
        b["commits"] = commits.get(b["request_id"], [])
        b["applied_on"] = sorted(applied.get(mid, [])) if mid else []
        branches.append(b)
    targets = conn.execute(TARGET_SELECT + " WHERE t.is_active ORDER BY t.client, array_position(ARRAY['dev', 'stg', 'prod'], t.environment), t.id").fetchall()
    main = conn.execute("SELECT max(version_number) AS v FROM migrations").fetchone()["v"]
    # A última versão fechada (a da demanda); main_version fica como a ordem interna.
    main_release = conn.execute("""SELECT release_label(release_id) AS l FROM migrations
                                   WHERE version_number IS NOT NULL ORDER BY version_number DESC LIMIT 1""").fetchone()
    return {"main_version": main, "main_release": main_release["l"] if main_release else None,
            "branches": branches, "targets": targets}
