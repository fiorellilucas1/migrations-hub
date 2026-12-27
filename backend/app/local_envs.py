"""Ambientes locais: containers Postgres no PC de cada pessoa, no schema de um escopo.

O hub só guarda os pedidos (`local_jobs`) e o que o agente conta; quem mexe no Docker é o agente local (pasta `agent/`),
que chama o hub com uma chave própria. A chave só serve para as rotas `/local-agent`: não age como a pessoa no resto da
API. Cada pessoa tem um agente (um PC) e só vê os containers dela.

O container nasce da v0 do escopo mais uma lista fixa de versões, decidida na criação: todas (`latest`) ou as que estão
aplicadas num ambiente do cliente (`dev`, `stg`, `prod`).
"""
from __future__ import annotations

import secrets
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from . import baselines, drift, org_check
from .auth import INACTIVE, OUT_OF_ORG, USER_COLS
from .generation import SHARED
from .git import GitError, GitProvider
from .tokens import TokenError, token_hash

KEY_PREFIX = "hublocal_"
CONNECTED_SECONDS = 20   # o agente chama a cada 2 s, e a cada 5 s no meio de um pedido
MIRRORS = ("latest", "dev", "stg", "prod")
BUILDS = ("create", "recreate")
ACTIVE = "('queued', 'running')"


class LocalError(Exception):
    """Pedido que não dá para atender agora (vira 409)."""


# --- agente ----------------------------------------------------------------

def new_key(conn: Connection, user_id: int) -> str:
    """Chave nova do agente da pessoa. A anterior deixa de valer."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    conn.execute("""INSERT INTO local_agents (user_id, token_hash) VALUES (%s, %s)
                    ON CONFLICT (user_id) DO UPDATE SET token_hash = EXCLUDED.token_hash, created_at = now(),
                                                        last_seen_at = NULL, docker_version = NULL""",
                 (user_id, token_hash(key)))
    return key


def forget(conn: Connection, user_id: int) -> None:
    """Desconecta o PC: a chave deixa de valer. Os containers ficam onde estão."""
    conn.execute("DELETE FROM local_agents WHERE user_id = %s", (user_id,))


def agent_user(conn: Connection, app_state: Any, key: str | None) -> dict[str, Any]:
    """O dono da chave, conferido como numa sessão: ativo e, no modo github, ainda na org."""
    row = conn.execute("SELECT user_id FROM local_agents WHERE token_hash = %s", (token_hash(key or ""),)).fetchone()
    if row is None:
        raise TokenError(401, "Chave do agente inválida ou trocada. Gere outro comando em Ambientes locais.")
    user = conn.execute(f"SELECT {USER_COLS} FROM users WHERE id = %s", (row["user_id"],)).fetchone()
    if not user["is_active"]:
        raise TokenError(403, INACTIVE)
    settings = app_state.settings
    if settings.auth_mode == "github" and not user["is_bootstrap"] and not org_check.still_member(app_state, user):
        raise TokenError(403, OUT_OF_ORG.format(org=settings.github_org))
    return user


def agent_view(conn: Connection, user_id: int) -> dict[str, Any]:
    row = conn.execute("""SELECT last_seen_at, docker_version,
                                 coalesce(last_seen_at > now() - make_interval(secs => %s), false) AS connected
                          FROM local_agents WHERE user_id = %s""", (CONNECTED_SECONDS, user_id)).fetchone()
    return row or {"last_seen_at": None, "docker_version": None, "connected": False}


# --- versões ---------------------------------------------------------------

def plan(conn: Connection, scope: str, mirrors: str) -> list[int] | None:
    """As migrations do container, na ordem de aplicação. None: o cliente não tem banco nesse ambiente."""
    if mirrors == "latest":
        rows = conn.execute("""SELECT id FROM migrations WHERE version_number IS NOT NULL AND scope IN (%s, %s)
                               ORDER BY version_number""", (SHARED, scope)).fetchall()
        return [r["id"] for r in rows]
    target = conn.execute("SELECT id FROM target_databases WHERE client = %s AND environment = %s AND is_active",
                          (scope, mirrors)).fetchone()
    if target is None:
        return None
    rows = conn.execute("""SELECT m.id FROM applied_migrations a JOIN migrations m ON m.id = a.migration_id
                           WHERE a.target_database_id = %s ORDER BY m.version_number""", (target["id"],)).fetchall()
    return [r["id"] for r in rows]


def pair(conn: Connection, migration_ids: list[int]) -> str:
    """O par WL.X de uma lista de migrations, como `target_version` faz para um banco."""
    return conn.execute(
        """SELECT coalesce(max(r.number) FILTER (WHERE r.scope = 'whitelabel'), 0) || '.' ||
                  coalesce(max(r.number) FILTER (WHERE r.scope <> 'whitelabel'), 0) AS v
           FROM migrations m JOIN releases r ON r.id = m.release_id WHERE m.id = ANY(%s::bigint[])""",
        (migration_ids,)).fetchone()["v"]


def versions(conn: Connection, migration_ids: list[int]) -> list[dict[str, Any]]:
    """O que é cada migration da lista, na mesma ordem."""
    return conn.execute(
        """SELECT m.id AS migration_id, coalesce(release_label(m.release_id), m.changeset_id) AS label, m.scope, r.title,
                  m.request_id
           FROM migrations m JOIN requests r ON r.id = m.request_id
           WHERE m.id = ANY(%s::bigint[]) ORDER BY array_position(%s::bigint[], m.id)""",
        (migration_ids, migration_ids)).fetchall()


def missing(conn: Connection, env: dict[str, Any]) -> list[int]:
    """O que falta entrar: o que ficou de uma aplicação que falhou e o que saiu depois da criação."""
    now = plan(conn, env["scope"], env["mirrors"]) or []
    return env["migration_ids"][env["applied_count"]:] + [i for i in now if i not in set(env["migration_ids"])]


def preview(conn: Connection, scope: str, mirrors: str) -> dict[str, Any]:
    """O que entraria num container criado agora."""
    ids = plan(conn, scope, mirrors)
    if ids is None:
        raise LocalError(f"{scope} não tem banco de {mirrors} cadastrado.")
    return {"baseline_at": _baseline_at(conn, scope), "applied": [], "missing": versions(conn, ids),
            "changes": None}


def contents(conn: Connection, env: dict[str, Any]) -> dict[str, Any]:
    """O que está no container e o que falta."""
    return {"baseline_at": _baseline_at(conn, env["scope"]),
            "applied": versions(conn, env["migration_ids"][:env["applied_count"]]),
            "missing": versions(conn, missing(conn, env)), "changes": env["changes"]}


def _baseline_at(conn: Connection, scope: str) -> Any:
    base = baselines.current(conn, scope)
    return base["created_at"] if base else None


def options(conn: Connection) -> list[dict[str, Any]]:
    """O que dá para criar: os escopos com v0 e, em cada um, a última versão e os ambientes com banco."""
    scopes = conn.execute("SELECT DISTINCT scope FROM baselines ORDER BY scope").fetchall()
    out = []
    for scope in sorted((r["scope"] for r in scopes), key=lambda s: (s != SHARED, s)):
        plans = [(m, plan(conn, scope, m)) for m in MIRRORS]
        out.append({"scope": scope,
                    "versions": [{"mirrors": m, "version": pair(conn, p)} for m, p in plans if p is not None]})
    return out


# --- containers ------------------------------------------------------------

def _status(env: dict[str, Any], job: dict[str, Any] | None) -> str:
    if job and job["status"] in ("queued", "running"):
        if job["kind"] == "create" and env["ready"]:
            return "updating"
        return {"create": "creating", "recreate": "recreating", "check": "checking", "start": "starting", "stop": "stopping", "remove": "removing"}[job["kind"]]
    if not env["ready"]:
        return "failed"
    return env["docker_state"] or "stopped"


def view(conn: Connection, env: dict[str, Any]) -> dict[str, Any]:
    job = conn.execute("SELECT kind, status, steps, error, log IS NOT NULL AS has_log FROM local_jobs WHERE env_id = %s "
                       "ORDER BY id DESC LIMIT 1", (env["id"],)).fetchone()
    status = _status(env, job)
    show_steps = job and job["kind"] in BUILDS and job["status"] in ("queued", "running", "failed")
    return {"id": env["id"], "name": env["name"], "scope": env["scope"], "mirrors": env["mirrors"], "status": status,
            "port": env["port"], "database": env["name"],
            "version": pair(conn, env["migration_ids"][:env["applied_count"]]),
            "target_version": pair(conn, env["migration_ids"]),
            "behind": len(missing(conn, env)),
            "steps": job["steps"] if show_steps else [],
            "note": next((s["note"] for s in job["steps"] if s.get("note")), None)
                    if job and job["kind"] in BUILDS and job["status"] == "succeeded" else None,
            "error": job["error"] if job and job["status"] == "failed" else None,
            "has_log": bool(job and job["has_log"]), "created_at": env["created_at"]}


def envs(conn: Connection, user_id: int) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM local_envs WHERE user_id = %s ORDER BY id DESC", (user_id,)).fetchall()
    return [view(conn, r) for r in rows]


def load(conn: Connection, user_id: int, env_id: int) -> dict[str, Any] | None:
    return conn.execute("SELECT * FROM local_envs WHERE id = %s AND user_id = %s FOR UPDATE", (env_id, user_id)).fetchone()


def _need_agent(conn: Connection, user_id: int) -> None:
    if not agent_view(conn, user_id)["connected"]:
        raise LocalError("O agente do seu PC está desconectado. Veja se o Docker está aberto.")


def _enqueue(conn: Connection, env_id: int, kind: str) -> None:
    conn.execute("INSERT INTO local_jobs (env_id, kind) VALUES (%s, %s)", (env_id, kind))


def create(conn: Connection, user_id: int, scope: str, mirrors: str) -> dict[str, Any]:
    _need_agent(conn, user_id)
    if baselines.current(conn, scope) is None:
        raise LocalError(f"O escopo {scope} não tem v0 cadastrada. Peça a um gestor (Gestão → Escopos).")
    ids = plan(conn, scope, mirrors)
    if ids is None:
        raise LocalError(f"{scope} não tem banco de {mirrors} cadastrado.")
    # Dois cliques seguidos: o segundo espera o primeiro e pega o próximo nome.
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub-local-envs'), %s::int)", (user_id,))
    base = f"{scope}-local" + ("" if mirrors == "latest" else f"-{mirrors}")
    taken = {r["name"] for r in conn.execute("SELECT name FROM local_envs WHERE user_id = %s", (user_id,)).fetchall()}
    name, n = base, 2
    while name in taken:
        name, n = f"{base}-{n}", n + 1
    env = conn.execute("""INSERT INTO local_envs (user_id, name, scope, mirrors, migration_ids)
                          VALUES (%s, %s, %s, %s, %s) RETURNING *""", (user_id, name, scope, mirrors, ids)).fetchone()
    _enqueue(conn, env["id"], "create")
    return view(conn, env)


def act(conn: Connection, env: dict[str, Any], action: str) -> dict[str, Any]:
    """`start`, `stop`, `retry` (continua uma criação que falhou), `update` (aplica o que falta), `check` (procura o que
    foi mudado na mão), `recreate` (apaga os dados e cria de novo) ou `remove` (também cancela a criação em andamento)."""
    _need_agent(conn, env["user_id"])
    status = view(conn, env)["status"]
    allowed = {"start": ("stopped",), "stop": ("running",), "retry": ("failed",), "update": ("running", "stopped"),
               "check": ("running",), "recreate": ("running", "stopped", "failed", "missing"),
               "remove": ("running", "stopped", "failed", "missing", "creating")}[action]
    if status not in allowed:
        raise LocalError(f"{env['name']} mudou de estado. Atualize a tela e tente de novo.")
    if action == "update":
        todo = missing(conn, env)
        if not todo:
            raise LocalError(f"{env['name']} já está em dia.")
        # O que já entrou fica na frente: `applied_count` conta o começo da lista.
        env["migration_ids"] = env["migration_ids"][:env["applied_count"]] + todo
        conn.execute("UPDATE local_envs SET migration_ids = %s, changes = NULL WHERE id = %s", (env["migration_ids"], env["id"]))
    if action == "recreate":
        # Do zero é como um container novo: as versões de agora. Sem o banco do cliente no hub, ficam as que ele tinha.
        now = plan(conn, env["scope"], env["mirrors"])
        env.update(migration_ids=env["migration_ids"] if now is None else now, applied_count=0, ready=False)
        conn.execute("""UPDATE local_envs SET migration_ids = %s, applied_count = 0, ready = false, changes = NULL
                        WHERE id = %s""", (env["migration_ids"], env["id"]))
    if status == "creating":
        conn.execute(f"""UPDATE local_jobs SET status = 'canceled', finished_at = now()
                         WHERE env_id = %s AND status IN {ACTIVE}""", (env["id"],))
    _enqueue(conn, env["id"], "create" if action in ("retry", "update") else action)
    return view(conn, env)


# --- o que o agente faz ----------------------------------------------------

def seen(conn: Connection, user_id: int, docker_version: str | None, found: list[dict[str, Any]] | None) -> None:
    """Sinal de vida e o estado dos containers no PC (None: não olhou agora). Quem tem pedido em andamento não muda
    por aqui."""
    conn.execute("""UPDATE local_agents SET last_seen_at = now(), docker_version = coalesce(%s, docker_version)
                    WHERE user_id = %s""", (docker_version, user_id))
    if found is None:
        return
    states = {f["uid"]: f["state"] for f in found}
    for env in conn.execute(f"""SELECT id, uid::text AS uid, docker_state FROM local_envs e WHERE user_id = %s AND ready
                                AND NOT EXISTS (SELECT 1 FROM local_jobs j WHERE j.env_id = e.id AND j.status IN {ACTIVE})
                                """, (user_id,)).fetchall():
        state = states.get(env["uid"], "missing")
        if state != env["docker_state"]:
            conn.execute("UPDATE local_envs SET docker_state = %s WHERE id = %s", (state, env["id"]))


def next_job(conn: Connection, user_id: int) -> dict[str, Any] | None:
    """O pedido mais antigo da pessoa. Um `running` volta a sair: o agente faz um de cada vez, então ele morreu no meio,
    e todo pedido pode rodar de novo."""
    job = conn.execute(f"""SELECT j.id, j.kind, e.uid::text AS uid, e.name, e.port FROM local_jobs j
                           JOIN local_envs e ON e.id = j.env_id
                           WHERE e.user_id = %s AND j.status IN {ACTIVE} ORDER BY j.id LIMIT 1 FOR UPDATE OF j""",
                       (user_id,)).fetchone()
    if job:
        conn.execute("UPDATE local_jobs SET status = 'running' WHERE id = %s", (job["id"],))
    return job


def agent_job(conn: Connection, user_id: int, job_id: int) -> dict[str, Any] | None:
    return conn.execute("""SELECT j.id, j.kind, j.status, j.env_id, e.scope,
                                  CASE WHEN j.kind = 'check' THEN e.migration_ids[:e.applied_count] ELSE e.migration_ids END
                                      AS migration_ids FROM local_jobs j
                           JOIN local_envs e ON e.id = j.env_id WHERE j.id = %s AND e.user_id = %s FOR UPDATE""",
                        (job_id, user_id)).fetchone()


def bundle(conn: Connection, git: GitProvider, job: dict[str, Any], image: str) -> dict[str, Any]:
    """Tudo o que o agente precisa para criar, ou para montar o esperado de uma comparação: a imagem, a v0 e os arquivos das versões, na ordem."""
    base = baselines.current(conn, job["scope"])
    if base is None:
        raise GitError(f"o escopo {job['scope']} não tem v0")
    rows = conn.execute("""SELECT m.file_path, m.merge_commit_sha, coalesce(release_label(m.release_id), m.changeset_id) AS label
                           FROM migrations m WHERE m.id = ANY(%s::bigint[]) ORDER BY array_position(%s::bigint[], m.id)""",
                        (job["migration_ids"], job["migration_ids"])).fetchall()
    # No GitHub é uma chamada por arquivo, e são centenas: várias de cada vez.
    with ThreadPoolExecutor(8) as pool:
        sql, *contents = pool.map(lambda ref: git.read_file(*ref), [
            (base["commit_sha"], base["file_path"]), *((r["merge_commit_sha"], r["file_path"]) for r in rows)])
    return {"image": image, "baseline": {"sha256": base["sha256"], "sql": sql},
            "versions": [{"label": r["label"], "file_path": r["file_path"], "content": c} for r, c in zip(rows, contents)]}


def changes(photo: str, expected: str) -> dict[str, Any]:
    """O que o container tem de diferente das versões dele, pela mesma comparação do drift: os objetos, o SQL que leva
    o esperado até o container (vira a requisição) e o que volta (o rollback dela)."""
    items = drift.compare(photo, expected)
    go, back = drift.script(items, "accept"), drift.script(items, "revert")
    return {"objects": [it.object_key for it in items], "sql": go.sql, "rollback_sql": back.sql,
            "unsupported": sorted({*go.unsupported, *back.unsupported})}


def finish(conn: Connection, job: dict[str, Any], *, ok: bool, error: str | None, log: str | None,
           found: dict[str, Any] | None = None) -> None:
    conn.execute("""UPDATE local_jobs SET status = %s, error = %s, log = %s, finished_at = now() WHERE id = %s""",
                 ("succeeded" if ok else "failed", None if ok else error, log, job["id"]))
    if not ok:
        return
    if job["kind"] == "remove":
        conn.execute("DELETE FROM local_envs WHERE id = %s", (job["env_id"],))
    elif job["kind"] == "check":
        conn.execute("""UPDATE local_envs SET changes = %s::jsonb || jsonb_build_object('checked_at', now()) WHERE id = %s""",
                     (Jsonb(found), job["env_id"]))
    elif job["kind"] in BUILDS:
        conn.execute("""UPDATE local_envs SET ready = true, docker_state = 'running',
                               applied_count = cardinality(migration_ids) WHERE id = %s""", (job["env_id"],))
    else:
        conn.execute("UPDATE local_envs SET docker_state = %s WHERE id = %s",
                     ("running" if job["kind"] == "start" else "stopped", job["env_id"]))
