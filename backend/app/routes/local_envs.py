"""Ambientes locais (tela "Ambientes locais") e as rotas do agente que roda no PC de cada pessoa.

- `/local/...`: a pessoa, pela sessão. Cada uma só vê e mexe no próprio PC; "como outra pessoa" dá 409.
- `/local-agent/...`: o agente, com a chave dele em `Authorization: Bearer`.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import Field

from .. import drift, local_envs
from ..auth import current_user
from ..db import get_conn
from ..generation import SCOPE
from ..git import GitError
from ..schemas import Strict
from ..tokens import TokenError, bearer

router = APIRouter(tags=["local"])

LOG_LIMIT = 100_000


def me_only(user=Depends(current_user)) -> dict[str, Any]:
    if user.get("impersonated_by"):
        raise HTTPException(409, "Volte a ser você mesmo para usar os ambientes locais: eles são do PC de cada pessoa.")
    return user


def agent(request: Request, conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    try:
        return local_envs.agent_user(conn, request.app.state, bearer(request.headers.get("authorization")))
    except TokenError as e:
        raise HTTPException(e.status, str(e)) from e


# --- a pessoa --------------------------------------------------------------

@router.get("/local")
def get_local(user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    return {"agent": local_envs.agent_view(conn, user["id"]), "envs": local_envs.envs(conn, user["id"])}


@router.get("/local/options")
def get_options(user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    return {"items": local_envs.options(conn)}


@router.get("/local/preview")
def get_preview(scope: str = Query(pattern=SCOPE.pattern), mirrors: Literal["latest", "dev", "stg", "prod"] = "latest",
                user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    try:
        return local_envs.preview(conn, scope, mirrors)
    except local_envs.LocalError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/local/key", status_code=201)
def create_key(request: Request, user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    s = request.app.state.settings
    return {"key": local_envs.new_key(conn, user["id"]), "image": s.local_agent_image, "hub_url": s.public_url or None}


@router.delete("/local/key", status_code=204)
def delete_key(user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    local_envs.forget(conn, user["id"])


class EnvCreate(Strict):
    scope: str = Field(pattern=SCOPE.pattern)
    mirrors: Literal["latest", "dev", "stg", "prod"] = "latest"


@router.post("/local/envs", status_code=202)
def create_env(body: EnvCreate, user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    try:
        return local_envs.create(conn, user["id"], body.scope, body.mirrors)
    except local_envs.LocalError as e:
        raise HTTPException(409, str(e)) from e


def _env(conn: Connection, user: dict[str, Any], env_id: int) -> dict[str, Any]:
    env = local_envs.load(conn, user["id"], env_id)
    if env is None:
        raise HTTPException(404, "Container não encontrado.")
    return env


def _act(conn: Connection, user: dict[str, Any], env_id: int, action: str) -> dict[str, Any]:
    try:
        return local_envs.act(conn, _env(conn, user, env_id), action)
    except local_envs.LocalError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/local/envs/{env_id}/{action}", status_code=202)
def act_env(env_id: int, action: Literal["start", "stop", "retry", "update", "check", "recreate"], user=Depends(me_only),
            conn: Connection = Depends(get_conn, scope="function")):
    return _act(conn, user, env_id, action)


@router.delete("/local/envs/{env_id}", status_code=202)
def remove_env(env_id: int, user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    return _act(conn, user, env_id, "remove")


@router.get("/local/envs/{env_id}/versions")
def env_versions(env_id: int, user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    return local_envs.contents(conn, _env(conn, user, env_id))


@router.get("/local/envs/{env_id}/log")
def env_log(env_id: int, user=Depends(me_only), conn: Connection = Depends(get_conn, scope="function")):
    env = _env(conn, user, env_id)
    row = conn.execute("SELECT log FROM local_jobs WHERE env_id = %s AND log IS NOT NULL ORDER BY id DESC LIMIT 1",
                       (env["id"],)).fetchone()
    return {"log": row["log"] if row else ""}


# --- o agente --------------------------------------------------------------

class Found(Strict):
    uid: str = Field(max_length=64)
    state: Literal["running", "stopped"]


class Poll(Strict):
    take: bool = Field(default=True, description="Falso: só o sinal de vida, no meio de um pedido.")
    docker_version: str | None = Field(default=None, max_length=60)
    containers: list[Found] | None = Field(default=None, max_length=500)


class Step(Strict):
    name: Literal["postgres", "v0", "versions", "verify"]
    status: Literal["pending", "running", "passed", "failed"]
    detail: str | None = Field(default=None, max_length=300)
    note: str | None = Field(default=None, max_length=500, description="O que a pessoa precisa saber mesmo dando certo.")


class Progress(Strict):
    steps: list[Step] = Field(max_length=10)
    port: int | None = Field(default=None, ge=1, le=65535)
    applied: int | None = Field(default=None, ge=0)


class Already(Strict):
    photo: str
    before: str
    after: str


class Result(Strict):
    ok: bool
    error: str | None = Field(default=None, max_length=4000)
    log: str | None = None
    photo: str | None = Field(default=None, description="Só no `check`: o pg_dump do container.")
    expected: str | None = Field(default=None, description="Só no `check`: o pg_dump da v0 mais as versões dele.")


@router.post("/local-agent/poll")
def poll(body: Poll, user=Depends(agent), conn: Connection = Depends(get_conn, scope="function")):
    local_envs.seen(conn, user["id"], body.docker_version,
                    None if body.containers is None else [c.model_dump() for c in body.containers])
    return {"job": local_envs.next_job(conn, user["id"]) if body.take else None}


def _job(conn: Connection, user: dict[str, Any], job_id: int) -> dict[str, Any]:
    job = local_envs.agent_job(conn, user["id"], job_id)
    if job is None:
        raise HTTPException(404, "Pedido não encontrado.")
    return job


@router.get("/local-agent/jobs/{job_id}/bundle")
def job_bundle(job_id: int, request: Request, user=Depends(agent), conn: Connection = Depends(get_conn, scope="function")):
    job = _job(conn, user, job_id)
    if job["kind"] not in (*local_envs.BUILDS, "check") or job["status"] != "running":
        raise HTTPException(409, "Só um pedido de criação ou de comparação em andamento tem arquivos.")
    try:
        return local_envs.bundle(conn, request.app.state.git, job, request.app.state.settings.local_pg_image)
    except GitError as e:
        raise HTTPException(502, f"O hub não conseguiu ler o repositório de changelogs: {e}") from e


@router.post("/local-agent/jobs/{job_id}/progress")
def job_progress(job_id: int, body: Progress, user=Depends(agent), conn: Connection = Depends(get_conn, scope="function")):
    """O andamento. `canceled` na resposta: a pessoa desistiu, e o agente larga o pedido."""
    job = _job(conn, user, job_id)
    if job["status"] != "running":
        return {"canceled": True}
    steps = [s.model_dump(exclude=None if s.note else {"note"}) for s in body.steps]
    conn.execute("UPDATE local_jobs SET steps = %s WHERE id = %s", (Jsonb(steps), job_id))
    conn.execute("""UPDATE local_envs SET port = coalesce(%s, port),
                           applied_count = least(coalesce(%s, applied_count), cardinality(migration_ids)) WHERE id = %s""",
                 (body.port, body.applied if job["kind"] in local_envs.BUILDS else None, job["env_id"]))
    return {"canceled": False}


@router.post("/local-agent/jobs/{job_id}/already")
def job_already(job_id: int, body: Already, user=Depends(agent), conn: Connection = Depends(get_conn, scope="function")):
    """Uma versão falhou: o container já tem o que ela faz? É o caso da mudança feita na mão que virou requisição."""
    _job(conn, user, job_id)
    return {"already": drift.already_there(body.photo, body.before, body.after)}


@router.post("/local-agent/jobs/{job_id}/result", status_code=204)
def job_result(job_id: int, body: Result, user=Depends(agent), conn: Connection = Depends(get_conn, scope="function")):
    job = _job(conn, user, job_id)
    found = None
    if job["kind"] == "check" and body.ok:
        if body.photo is None or body.expected is None:
            raise HTTPException(400, "Uma comparação precisa dos dois schemas.")
        found = local_envs.changes(body.photo, body.expected)
    if job["status"] == "running":   # cancelado no meio: o resultado não interessa mais
        local_envs.finish(conn, job, ok=body.ok, error=body.error or "O agente não disse o motivo.",
                          log=body.log[-LOG_LIMIT:] if body.log else None, found=found)
