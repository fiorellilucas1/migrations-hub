"""Requisições: criar, listar, detalhar e corrigir. A geração roda na hora, a cada criação ou correção."""
from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg import Connection
from psycopg.types.json import Jsonb

from .. import alerts, checks, releases, views
from . import jira
from ..auth import current_user, require_writer
from ..db import get_conn
from ..generation import GenerationError, generate
from ..git import GitError
from ..schema_state import facts_for
from ..schemas import RequestCreate, RequestUpdate, check_mode
from ..views import RETESTING

router = APIRouter(prefix="/requests", tags=["requests"])

# Status em que o solicitante pode corrigir. Fora daqui: em andamento (awaiting_publish, awaiting_checks,
# checking) ou merged.
# Corrigir depois de aprovada gera commit novo, e a aprovação antiga deixa de valer.
EDITABLE = {"generation_failed", "rejected", "awaiting_dba", "approved"}

REQUEST_SELECT = f"""
    SELECT r.id, r.title, r.mode, r.scope, r.input, r.status, {RETESTING} AS retesting,
           r.generation_error, r.branch, r.publish_error,
           r.reverts_version, r.schema_facts, r.schema_version, r.created_via, r.created_at, r.updated_at,
           r.jira_issue_key, r.jira_issue_summary, r.reverts_release_id,
           release_label(r.reverts_release_id) AS reverts_release_label,
           r.keeps_drift_target_id, r.keeps_drift_check_id,
           (SELECT t.client || '/' || t.environment FROM target_databases t WHERE t.id = r.keeps_drift_target_id) AS keeps_drift_target,
           u.id AS requester_id, u.github_login AS requester_login, u.name AS requester_name
    FROM requests r
    JOIN users u ON u.id = r.requester_id
"""


def _request_out(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "requester": {"id": row["requester_id"], "github_login": row["requester_login"],
                      "name": row["requester_name"]},
        "title": row["title"],
        "mode": row["mode"],
        "scope": row["scope"],
        "input": row["input"],
        "status": row["status"],
        # Em awaiting_dba, mas fora da Fila do DBA até o novo teste terminar: conta e filtra como em checks.
        "retesting": bool(row.get("retesting")),
        "generation_error": row["generation_error"],
        "branch": row["branch"],
        "publish_error": row["publish_error"],
        "reverts_version": row["reverts_version"],
        # A versão inteira que esta requisição desfaz (Reverter… no banco).
        # "Manter no banco": o drift que esta requisição oficializa (o banco de onde veio e a comparação).
        "keeps_drift": ({"target_database_id": row["keeps_drift_target_id"], "target": row["keeps_drift_target"],
                         "drift_check_id": row["keeps_drift_check_id"]} if row["keeps_drift_target_id"] else None),
        "reverts_release": ({"id": row["reverts_release_id"], "label": row["reverts_release_label"]}
                            if row["reverts_release_id"] else None),
        "created_via": row["created_via"],
        # A demanda do Jira (cópia do título de quando foi vinculada); o status de agora vem de GET /jira/issues/{key}.
        "jira": ({"key": row["jira_issue_key"], "summary": row["jira_issue_summary"]}
                 if row["jira_issue_key"] else None),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _run_generation(row: dict[str, Any]):
    """Devolve (arquivo, None) ou (None, motivo)."""
    try:
        f = generate(request_id=row["id"], title=row["title"], mode=row["mode"], scope=row["scope"],
                     input=row["input"], author=row["requester_login"], facts=row["schema_facts"])
        return f, None
    except GenerationError as e:
        return None, str(e)


def _load(conn: Connection, request_id: int) -> dict[str, Any]:
    row = conn.execute(REQUEST_SELECT + " WHERE r.id = %s", (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Requisição {request_id} não encontrada.")
    return row


def _apply_generation(conn: Connection, row: dict[str, Any], event: str, actor_id: int) -> dict[str, Any]:
    """Lê o estado das colunas que a geração precisa, guarda na requisição e gera (criar e corrigir).
    O worker e o detalhe geram com os fatos guardados, então o arquivo publicado é o mesmo daqui.
    `event`: request.created ou request.edited, para os alertas."""
    facts, version = facts_for(conn, row["scope"], row["mode"], row["input"])
    conn.execute("UPDATE requests SET schema_facts = %s, schema_version = %s WHERE id = %s",
                 (Jsonb(facts) if version is not None else None, version, row["id"]))
    row = {**row, "schema_facts": facts if version is not None else None, "schema_version": version}
    _, error = _run_generation(row)
    conn.execute(
        "UPDATE requests SET status = %s, generation_error = %s, updated_at = now() WHERE id = %s",
        ("generation_failed" if error else "awaiting_publish", error, row["id"]),
    )
    alerts.emit(conn, event, request_id=row["id"], actor_id=actor_id)
    if error:
        alerts.emit(conn, "request.generation_failed", request_id=row["id"], actor_id=actor_id, error=error)
    return _load(conn, row["id"])


def _detail(conn: Connection, row: dict[str, Any]) -> dict[str, Any]:
    out = _request_out(row)
    generated = None
    if row["status"] != "generation_failed":
        f, _ = _run_generation(row)
        generated = {"file_path": f.file_path, "content": f.content} if f else None
    out["generated_file"] = generated

    migrations = []
    for m in conn.execute(f"SELECT {views.MIGRATION_COLUMNS} FROM migrations m WHERE m.request_id = %s "
                          "ORDER BY m.id DESC", (row["id"],)).fetchall():
        runs = views.check_runs(conn, m["id"])
        migrations.append({**views.migration_out(conn, m, runs=runs), "check_runs": runs,
                           "decisions": views.decisions(conn, m["id"])})
    out["migrations"] = migrations
    return out


def _encode_cursor(last_id: int) -> str:
    return base64.urlsafe_b64encode(str(last_id).encode()).decode()


def _decode_cursor(cursor: str) -> int:
    try:
        return int(base64.urlsafe_b64decode(cursor.encode()).decode())
    except Exception:
        raise HTTPException(400, "cursor inválido")


@router.post("/preview")
def preview_request(body: RequestCreate, user=Depends(current_user),
                    conn: Connection = Depends(get_conn, scope="function")):
    """O arquivo que a criação geraria (id 0), ou os erros da geração. Não grava nada."""
    return preview(conn, user, body)


def preview(conn: Connection, user: dict[str, Any], body: RequestCreate) -> dict[str, Any]:
    try:
        inp = body.input.model_dump(exclude_none=True)
        facts, _ = facts_for(conn, body.scope, body.mode, inp)
        f = generate(request_id=0, title=body.title, mode=body.mode, scope=body.scope,
                     input=inp, author=user["github_login"], facts=facts)
    except GenerationError as e:
        return {"file": None, "errors": e.errors}
    return {"file": {"file_path": f.file_path, "content": f.content}, "errors": []}


def jira_link(app: Any, user: dict[str, Any], key: str | None, *, creating: bool = False,
              removing: bool = False) -> dict[str, Any] | None:
    """A demanda a vincular, conferida no Jira (400 se não existe), ou None quando não vai demanda. Com o Jira ligado
    no hub, a demanda é obrigatória: criar sem ela ou tirar a que está vinculada dá 400."""
    if not key and jira.required(app) and (creating or removing):
        raise HTTPException(400, "Vincule a demanda do Jira: toda requisição nova precisa de uma." if creating
                            else "A demanda do Jira é obrigatória: dá para trocar, mas não para tirar.")
    return jira.issue_for_link(app, user["id"], key) if key else None


@router.post("", status_code=201)
def create_request(body: RequestCreate, request: Request, user=Depends(require_writer),
                   conn: Connection = Depends(get_conn, scope="function")):
    return create(conn, user, body, via="web",
                  jira_issue=jira_link(request.app, user, body.jira_issue, creating=True))


def create(conn: Connection, user: dict[str, Any], body: RequestCreate, via: str,
           jira_issue: dict[str, Any] | None = None) -> dict[str, Any]:
    """Cria a requisição e gera na hora. `via`: web (tela) ou mcp (cliente de IA). A permissão é de quem chama.
    `jira_issue`: a demanda já conferida no Jira (`jira_link`), quando `body.jira_issue` vem."""
    if body.jira_issue and not jira_issue:
        raise ValueError("jira_issue sem a demanda conferida no Jira")
    new_id = conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input, created_via, jira_issue_key,
                                 jira_issue_summary)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (user["id"], body.title, body.mode, body.scope, Jsonb(body.input.model_dump(exclude_none=True)), via,
         jira_issue["key"] if jira_issue else None, jira_issue["summary"] if jira_issue else None),
    ).fetchone()["id"]
    row = _apply_generation(conn, _load(conn, new_id), "request.created", user["id"])
    return _detail(conn, row)


@router.get("")
def list_requests(
    status: str | None = None,
    requester_id: int | None = None,
    scope: str | None = None,
    mine: bool = False,
    q: str | None = None,
    limit: int = Query(25, ge=1, le=100),
    cursor: str | None = None,
    user=Depends(current_user),
    conn: Connection = Depends(get_conn, scope="function"),
):
    where, params = [], []
    if status == "awaiting_dba":   # a Fila do DBA, como nas contagens: sem as que estão sendo testadas de novo
        where.append(f"r.status = 'awaiting_dba' AND NOT {RETESTING}")
    elif status == "checking":
        where.append(f"(r.status = 'checking' OR {RETESTING})")
    elif status:
        where.append("r.status = %s"); params.append(status)
    if requester_id is not None:
        where.append("r.requester_id = %s"); params.append(requester_id)
    if mine:
        where.append("r.requester_id = %s"); params.append(user["id"])
    if scope:
        where.append("r.scope = %s"); params.append(scope)
    term = (q or "").strip()
    if term:
        like = "%" + term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
        where.append("(r.title ILIKE %s OR r.jira_issue_key ILIKE %s OR u.github_login ILIKE %s OR r.id::text = %s)")
        params += [like, like, like, term.removeprefix("#")]
    if cursor:
        where.append("r.id < %s"); params.append(_decode_cursor(cursor))
    sql = REQUEST_SELECT + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.id DESC LIMIT %s"
    rows = conn.execute(sql, (*params, limit + 1)).fetchall()
    page = rows[:limit]
    next_cursor = _encode_cursor(page[-1]["id"]) if len(rows) > limit else None
    return {"items": [_request_out(r) for r in page], "next_cursor": next_cursor}


@router.get("/{request_id}")
def get_request(request_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return _detail(conn, _load(conn, request_id))


@router.patch("/{request_id}")
def update_request(request_id: int, body: RequestUpdate, request: Request, user=Depends(require_writer),
                   conn: Connection = Depends(get_conn, scope="function")):
    removing = "jira_issue" in body.model_fields_set and body.jira_issue is None
    return update(conn, user, request_id, body, jira_issue=jira_link(request.app, user, body.jira_issue, removing=removing))


def update(conn: Connection, user: dict[str, Any], request_id: int, body: RequestUpdate,
           jira_issue: dict[str, Any] | None = None) -> dict[str, Any]:
    """Corrige a requisição. `jira_issue`: a demanda já conferida no Jira quando `body.jira_issue` traz uma chave.
    Só trocar ou tirar a demanda não gera de novo (o arquivo não muda), mas testa de novo: a versão aberta é outra."""
    if body.jira_issue and not jira_issue:
        raise ValueError("jira_issue sem a demanda conferida no Jira")
    # A migration antes da requisição, na mesma ordem do runner quando termina um check.
    conn.execute("SELECT 1 FROM migrations WHERE request_id = %s ORDER BY id FOR UPDATE", (request_id,))
    row = conn.execute(REQUEST_SELECT + " WHERE r.id = %s FOR UPDATE OF r", (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Requisição {request_id} não encontrada.")
    if row["requester_id"] != user["id"]:
        raise HTTPException(403, "Só quem pediu pode corrigir a requisição.")
    if row["status"] not in EDITABLE:
        raise HTTPException(409, f"A requisição está em '{row['status']}'; só dá para corrigir em "
                                 f"{', '.join(sorted(EDITABLE))}.")
    if body.input is not None:
        try:
            check_mode(row["mode"], body.input)
        except ValueError as e:
            raise HTTPException(400, str(e))
    if "jira_issue" in body.model_fields_set:
        conn.execute("UPDATE requests SET jira_issue_key = %s, jira_issue_summary = %s, updated_at = now() "
                     "WHERE id = %s", (jira_issue["key"] if jira_issue else None,
                                      jira_issue["summary"] if jira_issue else None, request_id))
    if not body.changes_file():
        new_key = jira_issue["key"] if jira_issue else None
        if "jira_issue" in body.model_fields_set and new_key != row["jira_issue_key"] \
                and row["status"] in ("awaiting_dba", "approved"):
            m = conn.execute("SELECT id, scope FROM migrations WHERE request_id = %s ORDER BY id DESC LIMIT 1",
                             (request_id,)).fetchone()
            if m and not conn.execute("SELECT 1 FROM check_runs WHERE migration_id = %s AND status = 'queued'",
                                      (m["id"],)).fetchone():
                checks.enqueue(conn, m["id"], m["scope"])
        return _detail(conn, _load(conn, request_id))
    conn.execute(
        """UPDATE requests SET title = coalesce(%s, title), scope = coalesce(%s, scope),
                  input = coalesce(%s, input) WHERE id = %s""",
        (body.title, body.scope,
         Jsonb(body.input.model_dump(exclude_none=True)) if body.input is not None else None, request_id),
    )
    row = _apply_generation(conn, _load(conn, request_id), "request.edited", user["id"])
    return _detail(conn, row)


@router.post("/{request_id}/merge")
def merge_request(request_id: int, request: Request, user=Depends(current_user),
                  conn: Connection = Depends(get_conn, scope="function")):
    """Só para quem foi aprovada antes de a aprovação já pôr na versão (status `approved`): termina essa aprovação.
    Pede `can_approve` e o check em dia. Tudo numa transação: se o Git falha, nada é gravado no hub."""
    if not user["can_approve"]:
        raise HTTPException(403, "Você não tem permissão para aprovar (can_approve).")
    releases.lock(conn)
    row = conn.execute(REQUEST_SELECT + " WHERE r.id = %s FOR UPDATE OF r", (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Requisição {request_id} não encontrada.")
    if row["status"] != "approved":
        raise HTTPException(409, f"A requisição está em '{row['status']}'; só uma aprovada pode entrar na versão.")
    m = conn.execute(f"SELECT {views.MIGRATION_COLUMNS} FROM migrations m WHERE m.request_id = %s "
                     "ORDER BY m.id DESC LIMIT 1", (request_id,)).fetchone()
    approved = conn.execute("""SELECT 1 FROM decisions WHERE migration_id = %s AND origin = 'dba'
                               AND decision = 'approved'""", (m["id"],)).fetchone()
    if not approved:
        raise HTTPException(409, "O commit mais recente não tem aprovação do DBA.")
    enter_release(conn, request.app, row, m, user)
    return _detail(conn, _load(conn, request_id))


def enter_release(conn: Connection, app: Any, row: dict[str, Any], m: dict[str, Any],
                  user: dict[str, Any]) -> dict[str, Any]:
    """Põe a requisição na versão da demanda, se o último check passou e foi sobre a base de agora. Devolve a versão."""
    runs = views.check_runs(conn, m["id"])
    if views.batch_status(runs) != "succeeded":
        raise HTTPException(409, "A última rodada de checks deste commit não passou em todos os bancos.")
    if views.check_outdated(conn, m, views.latest_finished(runs)):
        raise HTTPException(409, "O check está desatualizado: a main ou a versão da demanda mudou depois dele. "
                                 "Rode os checks de novo antes de aprovar.")
    try:
        return releases.enter(conn, app.state.git, row, m, user["id"])
    except releases.ReleaseBusy as e:
        raise HTTPException(409, str(e))
    except GitError as e:
        raise HTTPException(502, f"Falha no Git; nada foi gravado. Tente de novo. ({e})")
