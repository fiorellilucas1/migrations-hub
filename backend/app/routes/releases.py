"""Versões agrupadas pela demanda do Jira: listar, detalhar e fechar (docs/plano-versao-jira.md)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg import Connection

from .. import releases
from ..auth import current_user
from ..db import get_conn
from ..git import GitError
from ..schemas import ScopeStr
from ..versions import CHANGELOG_PATH

router = APIRouter(prefix="/releases", tags=["releases"])


def _requests_of(conn: Connection, release_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    rows = conn.execute(
        """SELECT m.release_id, m.id AS migration_id, m.request_id, q.title, m.version_number, m.merged_at,
                  u.github_login AS requester
             FROM migrations m JOIN requests q ON q.id = m.request_id JOIN users u ON u.id = q.requester_id
            WHERE m.release_id = ANY(%s) AND m.merged_at IS NOT NULL
            ORDER BY m.merged_at, m.id""", (release_ids,)).fetchall()
    out: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault(r.pop("release_id"), []).append(r)
    return out


def _out(rel: dict[str, Any], reqs: list[dict[str, Any]], closer: str | None = None) -> dict[str, Any]:
    return {**rel, "label": releases.label(rel), "requests": reqs, "closed_by": closer}


def _load(conn: Connection, release_id: int, *, lock: bool = False) -> dict[str, Any]:
    rel = conn.execute(f"SELECT {releases.RELEASE_COLUMNS} FROM releases r WHERE r.id = %s"
                       + (" FOR UPDATE" if lock else ""), (release_id,)).fetchone()
    if rel is None:
        raise HTTPException(404, f"Versão {release_id} não encontrada.")
    return rel


def _detail(conn: Connection, rel: dict[str, Any]) -> dict[str, Any]:
    closer = None
    if rel["closed_by"] is not None:
        closer = conn.execute("SELECT github_login FROM users WHERE id = %s", (rel["closed_by"],)).fetchone()["github_login"]
    return _out(rel, _requests_of(conn, [rel["id"]]).get(rel["id"], []), closer)


@router.get("")
def list_releases(status: Literal["open", "closed"] | None = None, scope: ScopeStr | None = None,
                  user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """Abertas (e fechando) primeiro, da mais nova para a mais velha; depois as fechadas, da maior para a menor."""
    where, params = [], []
    if status == "open":
        where.append("r.status <> 'closed'")
    elif status == "closed":
        where.append("r.status = 'closed'")
    if scope:
        where.append("r.scope = %s"); params.append(scope)
    rows = conn.execute(
        f"""SELECT {releases.RELEASE_COLUMNS}, c.github_login AS closer FROM releases r
              LEFT JOIN users c ON c.id = r.closed_by
            {'WHERE ' + ' AND '.join(where) if where else ''}
            ORDER BY r.status = 'closed', r.major DESC NULLS FIRST, r.minor DESC NULLS FIRST, r.patch DESC,
                     r.created_at DESC
            LIMIT 200""", params).fetchall()
    reqs = _requests_of(conn, [r["id"] for r in rows])
    return {"items": [_out({k: v for k, v in r.items() if k != "closer"}, reqs.get(r["id"], []), r["closer"])
                      for r in rows]}


@router.get("/{release_id}")
def get_release(release_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return _detail(conn, _load(conn, release_id))


@router.post("/{release_id}/close")
def close_release(release_id: int, request: Request, user=Depends(current_user),
                  conn: Connection = Depends(get_conn, scope="function")):
    """Fecha a versão: o número (major.minor), um `version_number` por requisição na ordem do merge e o
    `changelog.yaml` da `main` com elas. Pede `can_merge`. Tudo numa transação: se o Git falha, nada é gravado."""
    if not user["can_merge"]:
        raise HTTPException(403, "Você não tem permissão para fechar versão (can_merge).")
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub-merge'))")
    rel = _load(conn, release_id, lock=True)
    if rel["status"] != "open":
        raise HTTPException(409, f"A versão está '{rel['status']}'; só dá para fechar uma aberta.")
    if not conn.execute("SELECT 1 FROM migrations WHERE release_id = %s AND merged_at IS NOT NULL",
                        (release_id,)).fetchone():
        raise HTTPException(409, "A versão não tem nenhuma requisição mergeada.")
    rel = releases.number(conn, rel, closed_by=user["id"])
    from ..worker import author_email
    try:
        request.app.state.git.commit_main(
            file_path=CHANGELOG_PATH, content=releases.changelog_content(conn),
            message=f"versão {releases.label(rel)}: {rel['jira_key']} ({rel['scope']})",
            author_name=user.get("name") or user["github_login"],
            author_email=author_email(user["github_id"], user["github_login"]))
    except GitError as e:
        raise HTTPException(502, f"Falha no Git; nada foi gravado. Tente de novo. ({e})")
    return _detail(conn, rel)
