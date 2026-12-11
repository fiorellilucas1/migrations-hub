"""Tela Gestão: o gestor (`can_manage_users`) vê todos os usuários, muda o que cada um pode fazer e cuida dos cargos.

- `GET /users`: lista paginada, com busca por login ou nome.
- `PATCH /users`: várias mudanças de uma vez, numa transação (tudo ou nada). Cada campo que mudou fica em
  `user_permission_changes` (quem mudou, de/para e quando).
- `GET /cargos`, `POST /cargos`, `PATCH /cargos/{key}`, `DELETE /cargos/{key}`: os cargos (pacotes de permissão).

Regras:
- todo cargo tem um acesso de base (viewer, dev ou dba), que vira o `role` de quem o recebe;
- dar um cargo a alguém aplica as permissões dele; os campos enviados junto valem por cima;
- mudar as permissões de um cargo muda as de todos que o têm (cada um no histórico);
- os cargos fixos (leitor, dev, dba) não são apagados nem renomeados; um cargo com gente não é apagado;
- leitor (viewer) não tem nenhuma permissão de escrita; aprovar é só de DBA (as duas também são CHECK no banco);
- auto-aprovar (`can_self_approve`) só com `can_approve` (CHECK no banco também);
- o gestor não muda as próprias permissões, nem tira o acesso de gestor nem se desativa: outro gestor faz.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from psycopg import Connection

from .. import alerts
from ..auth import require_manager
from ..db import get_conn
from ..schemas import CargoCreate, CargoPatch, UsersPatch

router = APIRouter(tags=["users"])

ROLE_FLAGS = ("can_create", "can_merge", "can_approve", "can_self_approve", "can_deploy_dev", "can_deploy_stg",
              "can_deploy_prod")
EDITABLE = ("role", "cargo", *ROLE_FLAGS, "can_manage_users", "is_active")
ADMIN_COLS = ("id, github_id, github_login, name, role, coalesce(cargo, role) AS cargo, can_create, can_merge, "
              "can_approve, can_deploy_dev, can_deploy_stg, can_deploy_prod, can_self_approve, can_manage_users, "
              "can_impersonate, is_active, is_bootstrap")
CARGO_COLS = f"key, name, base, builtin, {', '.join(ROLE_FLAGS)}"


@router.get("/users")
def list_users(q: str | None = None, page: int = Query(1, ge=1), per_page: int = Query(8, ge=1, le=100),
               user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    where, params = "", []
    if q and q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%"
        where, params = "WHERE github_login ILIKE %s OR coalesce(name, '') ILIKE %s", [like, like]
    total = conn.execute(f"SELECT count(*) AS n FROM users {where}", params).fetchone()["n"]
    rows = conn.execute(f"SELECT {ADMIN_COLS} FROM users {where} ORDER BY lower(github_login), id "
                        "LIMIT %s OFFSET %s", [*params, per_page, (page - 1) * per_page]).fetchall()
    return {"items": rows, "total": total, "page": page, "per_page": per_page}


def _validate(new: dict[str, Any], who: str) -> None:
    if new["role"] == "viewer":
        extra = [f for f in ROLE_FLAGS if new[f]]
        if extra:
            raise HTTPException(400, f"{who}: leitor só vê; não pode ter {', '.join(extra)}. Troque o cargo antes.")
    if new["can_approve"] and new["role"] != "dba":
        raise HTTPException(400, f"{who}: só DBA pode aprovar (can_approve).")
    if new["can_self_approve"] and not new["can_approve"]:
        raise HTTPException(400, f"{who}: auto-aprovar (can_self_approve) só com Aprovar (can_approve).")


def _validate_self(old: dict[str, Any], new: dict[str, Any]) -> None:
    """O gestor não mexe nas próprias permissões (nem cargo, nem acesso de gestor, nem se desativa): outro gestor faz."""
    if not new["can_manage_users"]:
        raise HTTPException(400, "Você não pode tirar o seu próprio acesso de gestor. Peça a outro gestor.")
    if not new["is_active"]:
        raise HTTPException(400, "Você não pode desativar a si mesmo. Peça a outro gestor.")
    if any(new[f] != old[f] for f in EDITABLE):
        raise HTTPException(400, "Você não pode mudar as suas próprias permissões. Peça a outro gestor.")


def _cargo(conn: Connection, key: str, *, lock: bool = False) -> dict[str, Any]:
    row = conn.execute(f"SELECT {CARGO_COLS} FROM cargos WHERE key = %s{' FOR UPDATE' if lock else ''}",
                       (key,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Cargo '{key}' não encontrado.")
    return row


def _write(conn: Connection, actor_id: int, old: dict[str, Any], new: dict[str, Any]) -> bool:
    """Grava o que mudou num usuário, com o histórico e o alerta. Devolve se mudou algo."""
    diff = [f for f in EDITABLE if new[f] != old[f]]
    if not diff:
        return False
    conn.execute(f"UPDATE users SET {', '.join(f'{f} = %s' for f in diff)} WHERE id = %s",
                 [*(new[f] for f in diff), old["id"]])
    for f in diff:
        conn.execute("""INSERT INTO user_permission_changes (user_id, changed_by, field, old_value, new_value)
                        VALUES (%s, %s, %s, %s, %s)""",
                     (old["id"], actor_id, f, str(old[f]).lower(), str(new[f]).lower()))
    alerts.emit(conn, "users.permissions_changed", subject_user_id=old["id"], actor_id=actor_id,
                changes=[{"field": f, "old": str(old[f]).lower(), "new": str(new[f]).lower()} for f in diff])
    return True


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
        sent = change.model_dump(exclude_none=True, exclude={"id", "role", "cargo"})
        new = dict(old)
        # O cargo manda: o role (enviado sozinho) vale como o cargo fixo dele.
        key = change.cargo or (change.role if change.role and change.role != old["role"] else None)
        if key and key != old["cargo"]:
            c = _cargo(conn, key)
            new.update(cargo=key, role=c["base"], **{f: c[f] for f in ROLE_FLAGS})
        if change.role and change.role != new["role"]:
            raise HTTPException(400, f"{old['github_login']}: o cargo '{new['cargo']}' é de acesso {new['role']}.")
        new.update(sent)
        _validate(new, old["github_login"])
        if change.id == user["id"]:
            _validate_self(old, new)
        _write(conn, user["id"], old, new)

    rows = conn.execute(f"SELECT {ADMIN_COLS} FROM users WHERE id = ANY(%s) ORDER BY lower(github_login), id",
                        (ids,)).fetchall()
    return {"items": rows}


# --- Cargos -----------------------------------------------------------------------------------------------------

def _cargo_out(conn: Connection, key: str) -> dict[str, Any]:
    return conn.execute(f"""SELECT {CARGO_COLS},
                                   (SELECT count(*) FROM users u WHERE coalesce(u.cargo, u.role) = c.key) AS users
                            FROM cargos c WHERE key = %s""", (key,)).fetchone()


def _cargo_key(name: str, taken: set[str]) -> str:
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_).strip("-")[:36] or "cargo"
    key, n = base, 2
    while key in taken:
        key, n = f"{base}-{n}", n + 1
    return key


def _check_cargo(c: dict[str, Any]) -> None:
    _validate({**c, "role": c["base"]}, f"cargo {c['name']}")


def _name_taken(conn: Connection, name: str, key: str | None = None) -> None:
    if conn.execute("SELECT 1 FROM cargos WHERE lower(name) = lower(%s) AND key IS DISTINCT FROM %s",
                    (name, key)).fetchone():
        raise HTTPException(409, f"Já existe um cargo chamado '{name}'.")


@router.get("/cargos")
def list_cargos(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    rows = conn.execute(f"""SELECT {CARGO_COLS},
                                   (SELECT count(*) FROM users u WHERE coalesce(u.cargo, u.role) = c.key) AS users
                            FROM cargos c
                            ORDER BY NOT builtin, array_position(ARRAY['viewer','dev','dba'], base), lower(name)
                            """).fetchall()
    return {"items": rows}


@router.post("/cargos", status_code=201)
def create_cargo(body: CargoCreate, user=Depends(require_manager),
                 conn: Connection = Depends(get_conn, scope="function")):
    name = body.name.strip()
    _name_taken(conn, name)
    c = {**_cargo(conn, body.base), **body.model_dump(exclude_none=True), "name": name, "builtin": False}
    _check_cargo(c)
    taken = {r["key"] for r in conn.execute("SELECT key FROM cargos").fetchall()}
    c["key"] = _cargo_key(name, taken)
    conn.execute(f"""INSERT INTO cargos (key, name, base, {', '.join(ROLE_FLAGS)})
                     VALUES (%s, %s, %s, {', '.join(['%s'] * len(ROLE_FLAGS))})""",
                 [c["key"], name, c["base"], *(c[f] for f in ROLE_FLAGS)])
    return _cargo_out(conn, c["key"])


@router.patch("/cargos/{key}")
def patch_cargo(key: str, body: CargoPatch, user=Depends(require_manager),
                conn: Connection = Depends(get_conn, scope="function")):
    """Muda o cargo e, na mesma transação, todo mundo que o tem (cada campo no histórico de cada pessoa)."""
    old = _cargo(conn, key, lock=True)
    sent = body.model_dump(exclude_none=True)
    if "name" in sent:
        sent["name"] = sent["name"].strip()
        if old["builtin"] and sent["name"] != old["name"]:
            raise HTTPException(400, "Os cargos fixos (leitor, dev, dba) não mudam de nome.")
        _name_taken(conn, sent["name"], key)
    new = {**old, **sent}
    _check_cargo(new)
    changed = [f for f in ("name", *ROLE_FLAGS) if new[f] != old[f]]
    if changed:
        conn.execute(f"UPDATE cargos SET {', '.join(f'{f} = %s' for f in changed)} WHERE key = %s",
                     [*(new[f] for f in changed), key])
    flags = [f for f in ROLE_FLAGS if new[f] != old[f]]
    if flags:
        people = conn.execute(f"SELECT {ADMIN_COLS} FROM users WHERE coalesce(cargo, role) = %s ORDER BY id FOR UPDATE",
                              (key,)).fetchall()
        for p in people:
            _write(conn, user["id"], p, {**p, **{f: new[f] for f in flags}})
    return _cargo_out(conn, key)


@router.delete("/cargos/{key}", status_code=204)
def delete_cargo(key: str, user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    c = _cargo(conn, key, lock=True)
    if c["builtin"]:
        raise HTTPException(400, "Os cargos fixos (leitor, dev, dba) não são apagados.")
    n = conn.execute("SELECT count(*) AS n FROM users WHERE cargo = %s", (key,)).fetchone()["n"]
    if n:
        raise HTTPException(409, f"O cargo '{c['name']}' tem {n} pessoa(s). Troque o cargo delas antes de apagar.")
    conn.execute("DELETE FROM cargos WHERE key = %s", (key,))
    return Response(status_code=204)
