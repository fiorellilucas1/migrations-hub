"""Tela Gestão: o gestor (`can_manage_users`) vê todos os usuários e muda o que cada um pode fazer no hub.

- `GET /users`: lista paginada, com busca por login ou nome.
- `PATCH /users`: várias mudanças de uma vez, numa transação (tudo ou nada). Cada campo que mudou fica em
  `user_permission_changes` (quem mudou, de/para e quando).

Regras:
- trocar o papel aplica as permissões padrão dele (`ROLE_DEFAULTS`); os campos enviados junto valem por cima;
- leitor (viewer) não tem nenhuma permissão de escrita; aprovar é só de DBA (as duas também são CHECK no banco);
- o gestor não tira o próprio acesso de gestor nem se desativa (evita ficar sem ninguém para configurar).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from psycopg import Connection

from .. import alerts
from ..auth import require_manager
from ..db import get_conn
from ..schemas import UsersPatch

router = APIRouter(tags=["users"])

ROLE_FLAGS = ("can_create", "can_merge", "can_approve", "can_deploy_dev", "can_deploy_stg", "can_deploy_prod")
ROLE_DEFAULTS: dict[str, dict[str, bool]] = {
    "viewer": dict.fromkeys(ROLE_FLAGS, False),
    "dev": {**dict.fromkeys(ROLE_FLAGS, False), "can_create": True},
    "dba": dict.fromkeys(ROLE_FLAGS, True),
}
EDITABLE = ("role", *ROLE_FLAGS, "can_manage_users", "is_active")
ADMIN_COLS = ("id, github_id, github_login, name, role, can_create, can_merge, can_approve, can_deploy_dev, "
              "can_deploy_stg, can_deploy_prod, can_manage_users, can_impersonate, is_active, is_bootstrap")


@router.get("/users")
def list_users(q: str | None = None, page: int = Query(1, ge=1), per_page: int = Query(8, ge=1, le=100),
               user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    where, params = "", []
    if q and q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\%").replace("_", "\_") + "%"
        where, params = "WHERE github_login ILIKE %s OR coalesce(name, '') ILIKE %s", [like, like]
    total = conn.execute(f"SELECT count(*) AS n FROM users {where}", params).fetchone()["n"]
    rows = conn.execute(f"SELECT {ADMIN_COLS} FROM users {where} ORDER BY lower(github_login), id "
                        "LIMIT %s OFFSET %s", [*params, per_page, (page - 1) * per_page]).fetchall()
    return {"items": rows, "total": total, "page": page, "per_page": per_page}


def _validate(new: dict[str, Any], *, is_self: bool) -> None:
    login = new["github_login"]
    if new["role"] == "viewer":
        extra = [f for f in ROLE_FLAGS if new[f]]
        if extra:
            raise HTTPException(400, f"{login}: leitor só vê; não pode ter {', '.join(extra)}. Troque o papel antes.")
    if new["can_approve"] and new["role"] != "dba":
        raise HTTPException(400, f"{login}: só DBA pode aprovar (can_approve).")
    if is_self and not new["can_manage_users"]:
        raise HTTPException(400, "Você não pode tirar o seu próprio acesso de gestor. Peça a outro gestor.")
    if is_self and not new["is_active"]:
        raise HTTPException(400, "Você não pode desativar a si mesmo. Peça a outro gestor.")


@router.patch("/users")
def patch_users(body: UsersPatch, user=Depends(require_manager),
                conn: Connection = Depends(get_conn, scope="function")):
    ids = [c.id for c in body.changes]
    if len(set(ids)) != len(ids):
        raise HTTPException(400, "Cada usuário aparece uma vez só em changes.")
    current = {r["id"]: r for r in conn.execute(
        f"SELECT {ADMIN_COLS} FROM users WHERE id = ANY(%s) ORDER BY id FOR UPDATE", (ids,)).fetchall()}
    missing = [i for i in ids if i not in current]
    if missing:
        raise HTTPException(404, f"Usuário {missing[0]} não encontrado.")

    for change in body.changes:
        old = current[change.id]
        sent = change.model_dump(exclude_none=True, exclude={"id"})
        new = dict(old)
        if "role" in sent and sent["role"] != old["role"]:
            new.update(role=sent["role"], **ROLE_DEFAULTS[sent["role"]])
        new.update(sent)
        _validate(new, is_self=change.id == user["id"])
        diff = [f for f in EDITABLE if new[f] != old[f]]
        if not diff:
            continue
        conn.execute(f"UPDATE users SET {', '.join(f'{f} = %s' for f in diff)} WHERE id = %s",
                     [*(new[f] for f in diff), change.id])
        for f in diff:
            conn.execute("""INSERT INTO user_permission_changes (user_id, changed_by, field, old_value, new_value)
                            VALUES (%s, %s, %s, %s, %s)""",
                         (change.id, user["id"], f, str(old[f]).lower(), str(new[f]).lower()))
        if diff:
            alerts.emit(conn, "users.permissions_changed", subject_user_id=change.id, actor_id=user["id"],
                        changes=[{"field": f, "old": str(old[f]).lower(), "new": str(new[f]).lower()} for f in diff])

    rows = conn.execute(f"SELECT {ADMIN_COLS} FROM users WHERE id = ANY(%s) ORDER BY lower(github_login), id",
                        (ids,)).fetchall()
    return {"items": rows}
