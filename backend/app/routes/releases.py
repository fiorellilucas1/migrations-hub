"""Versões agrupadas pela demanda do Jira: listar, detalhar e fechar (docs/plano-versao-jira.md)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg import Connection
from psycopg.types.json import Jsonb

from .. import releases
from ..auth import current_user
from ..db import get_conn
from ..git import GitError
from ..schemas import ReleaseClose, ReleaseRemove, ScopeStr
from .requests import _apply_generation, _detail as _req_detail, _load as _req_load
from .review import require_dba
from .versions import undo_sql

# Quantas requisições o título da reversão cita: uma versão de carga tinha 80 e o título tomava a tela.
TITLE_REQUESTS = 5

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


def _pending(conn: Connection, scope: str | None = None,
             jira_key: str | None = None) -> dict[tuple[str, str], list[dict[str, Any]]]:
    """Requisições com demanda que ainda não entraram na versão, por (demanda, escopo)."""
    rows = conn.execute(
        """SELECT r.id AS request_id, r.title, r.status, r.scope, r.jira_issue_key, r.jira_issue_summary,
                  u.github_login AS requester
             FROM requests r JOIN users u ON u.id = r.requester_id
            WHERE r.status = ANY(%(st)s) AND r.jira_issue_key IS NOT NULL
              AND r.scope = coalesce(%(scope)s, r.scope) AND r.jira_issue_key = coalesce(%(key)s, r.jira_issue_key)
            ORDER BY r.id""", {"st": list(releases.PENDING), "scope": scope, "key": jira_key}).fetchall()
    out: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        out.setdefault((r["jira_issue_key"], r["scope"]), []).append(r)
    return out


def _pending_out(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: r[k] for k in ("request_id", "title", "status", "requester")} for r in rows]


def _out(rel: dict[str, Any], reqs: list[dict[str, Any]], closer: str | None, parent: str | None,
         pending: list[dict[str, Any]]) -> dict[str, Any]:
    rel = {k: v for k, v in rel.items() if k not in ("close_requested_by", "checked_main")}
    return {**rel, "label": releases.label(rel), "parent_label": parent, "requests": reqs, "closed_by": closer,
            "pending": _pending_out(pending) if rel["status"] != "closed" else []}


def _load(conn: Connection, release_id: int, *, lock: bool = False) -> dict[str, Any]:
    rel = conn.execute(f"SELECT {releases.RELEASE_COLUMNS} FROM releases r WHERE r.id = %s"
                       + (" FOR UPDATE" if lock else ""), (release_id,)).fetchone()
    if rel is None:
        raise HTTPException(404, f"Versão {release_id} não encontrada.")
    return rel


def _detail(conn: Connection, rel: dict[str, Any]) -> dict[str, Any]:
    names = conn.execute("SELECT (SELECT github_login FROM users WHERE id = %s) AS closer, release_label(%s) AS parent",
                         (rel["closed_by"], rel["parent_id"])).fetchone()
    pending = _pending(conn, rel["scope"], rel["jira_key"]) if rel["jira_key"] else {}
    return _out(rel, _requests_of(conn, [rel["id"]]).get(rel["id"], []), names["closer"], names["parent"],
                pending.get((rel["jira_key"], rel["scope"]), []))


@router.get("")
def list_releases(status: Literal["open", "closed"] | None = None, scope: ScopeStr | None = None,
                  user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """Abertas (e fechando) primeiro, da mais nova para a mais velha; depois as fechadas, da maior para a menor.
    `upcoming`: demandas com requisição em andamento e nenhuma versão aberta ainda (nada aprovado)."""
    where, params = [], []
    if status == "open":
        where.append("r.status <> 'closed'")
    elif status == "closed":
        where.append("r.status = 'closed'")
    if scope:
        where.append("r.scope = %s"); params.append(scope)
    rows = conn.execute(
        f"""SELECT {releases.RELEASE_COLUMNS}, c.github_login AS closer,
                   release_label(r.parent_id) AS parent FROM releases r
              LEFT JOIN users c ON c.id = r.closed_by
            {'WHERE ' + ' AND '.join(where) if where else ''}
            ORDER BY r.status = 'closed', r.major DESC NULLS FIRST, r.minor DESC NULLS FIRST, r.patch DESC,
                     r.created_at DESC
            LIMIT 200""", params).fetchall()
    reqs = _requests_of(conn, [r["id"] for r in rows])
    pending = _pending(conn, scope) if status != "closed" else {}
    items = []
    for r in rows:
        closer, parent = r.pop("closer"), r.pop("parent")
        mine = pending.pop((r["jira_key"], r["scope"]), []) if r["status"] != "closed" else []
        items.append(_out(r, reqs.get(r["id"], []), closer, parent, mine))
    return {"items": items, "upcoming": [
        {"jira_key": key, "scope": sc, "jira_summary": rs[-1]["jira_issue_summary"], "pending": _pending_out(rs)}
        for (key, sc), rs in pending.items()]}


@router.get("/{release_id}")
def get_release(release_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return _detail(conn, _load(conn, release_id))


@router.post("/{release_id}/close")
def close_release(release_id: int, request: Request, body: ReleaseClose | None = None, user=Depends(current_user),
                  conn: Connection = Depends(get_conn, scope="function")):
    """Fecha a versão. Se ela já foi testada inteira sobre a `main` de agora, fecha na hora: o número (major.minor), um
    `version_number` por requisição na ordem em que entraram e o `changelog.yaml` da `main`. Se a `main` mudou desde o
    último check, fica `closing`: o runner testa a versão inteira e o worker fecha, ou ela volta para `open` com o
    motivo em `close_error`. Pede `can_merge`."""
    if not user["can_merge"]:
        raise HTTPException(403, "Você não tem permissão para fechar versão (can_merge).")
    releases.lock(conn)
    rel = _load(conn, release_id, lock=True)
    if rel["status"] != "open":
        raise HTTPException(409, "A versão já está fechando." if rel["status"] == "closing" else "A versão já está fechada.")
    if not releases.members(conn, release_id):
        raise HTTPException(409, "A versão não tem nenhuma requisição aprovada.")
    waiting = _pending(conn, rel["scope"], rel["jira_key"]).get((rel["jira_key"], rel["scope"]), [])
    if waiting and not (body and body.leave_pending):
        raise HTTPException(409, f"A demanda {rel['jira_key']} ainda tem requisição em andamento: "
                                 + ", ".join(f"#{r['request_id']}" for r in waiting)
                                 + ". Para fechar sem ela(s), confirme com leave_pending: true; quando aprovada(s), "
                                   "entra(m) num patch.")
    if not releases.already_tested(conn, rel):
        rel = conn.execute(f"""UPDATE releases r SET status = 'closing', close_requested_by = %s, close_error = NULL,
                                      checked_main = NULL WHERE id = %s RETURNING {releases.RELEASE_COLUMNS}""",
                           (user["id"], release_id)).fetchone()
        return _detail(conn, rel)
    try:
        rel = releases.finish(conn, request.app.state.git, rel, user)
    except GitError as e:
        raise HTTPException(502, f"Falha no Git; nada foi gravado. Tente de novo. ({e})")
    return _detail(conn, rel)


@router.post("/{release_id}/requests/{request_id}/remove")
def remove_request(release_id: int, request_id: int, body: ReleaseRemove, user=Depends(require_dba),
                   conn: Connection = Depends(get_conn, scope="function")):
    """Tira uma requisição da versão aberta, com motivo: ela fica reprovada, e quem pediu pode corrigir. É a saída
    quando a versão não fecha por causa dela. Devolve o detalhe da requisição. Pede `can_approve`."""
    if not user["can_approve"]:
        raise HTTPException(403, "Você não tem permissão para aprovar ou reprovar (can_approve).")
    releases.lock(conn)
    rel = _load(conn, release_id, lock=True)
    if rel["status"] != "open":
        raise HTTPException(409, "A versão está fechando; espere o teste terminar." if rel["status"] == "closing"
                            else "A versão já está fechada. Para desfazer, reverta a versão.")
    if not releases.remove(conn, rel, request_id, actor_id=user["id"], reason=body.reason):
        raise HTTPException(404, f"A requisição {request_id} não está nesta versão.")
    return _req_detail(conn, _req_load(conn, request_id))


@router.post("/{release_id}/revert", status_code=201)
def revert_release(release_id: int, user=Depends(require_dba), conn: Connection = Depends(get_conn, scope="function")):
    """Reverter para a frente a versão inteira: uma requisição no modo SQL que desfaz todas as requisições dela, da
    última para a primeira (`rollback_sql` refaz, na ordem). Vai com a demanda da versão, então na aprovação entra num
    patch dela (1.2 → 1.2.1). Segue o caminho normal: check, aprovação, fechamento e deploy em todos os bancos."""
    rel = _load(conn, release_id)
    if rel["status"] != "closed":
        raise HTTPException(409, "Só dá para reverter uma versão fechada.")
    label = releases.label(rel)
    open_ = conn.execute("""SELECT id FROM requests WHERE reverts_release_id = %s AND status <> 'rejected'
                            ORDER BY id DESC LIMIT 1""", (release_id,)).fetchone()
    if open_:
        raise HTTPException(409, f"A versão {label} já tem a reversão #{open_['id']}.")
    migs = conn.execute(
        """SELECT m.id AS migration_id, r.id AS request_id, r.title, r.mode, r.input
           FROM migrations m JOIN requests r ON r.id = m.request_id
           WHERE m.release_id = %s AND m.version_number IS NOT NULL ORDER BY m.version_number""",
        (release_id,)).fetchall()
    if not migs:
        raise HTTPException(409, f"A versão {label} não tem requisição mergeada.")
    pairs = [undo_sql(conn, m, f"A requisição #{m['request_id']}") for m in migs]
    sql_ = "\n\n".join(f"-- desfaz #{m['request_id']}: {m['title']}\n{undo}"
                        for m, (undo, _) in reversed(list(zip(migs, pairs))))
    rollback = "\n\n".join(f"-- refaz #{m['request_id']}: {m['title']}\n{redo}" for m, (_, redo) in zip(migs, pairs))
    title = f"Reverte {label}" + (f" ({rel['jira_key']})" if rel["jira_key"] else "") + ": " + \
        ", ".join(f"#{m['request_id']}" for m in migs[:TITLE_REQUESTS])
    if len(migs) > TITLE_REQUESTS:   # a lista inteira está no SQL, requisição por requisição
        title += f" e mais {len(migs) - TITLE_REQUESTS}"
    new_id = conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input, reverts_release_id, jira_issue_key,
                                 jira_issue_summary)
           VALUES (%s, %s, 'sql', %s, %s, %s, %s, %s) RETURNING id""",
        (user["id"], title, rel["scope"], Jsonb({"sql": sql_, "rollback_sql": rollback}), release_id,
         rel["jira_key"], rel["jira_summary"] if rel["jira_key"] else None),
    ).fetchone()["id"]
    return _req_detail(conn, _apply_generation(conn, _req_load(conn, new_id), "request.created", user["id"]))
