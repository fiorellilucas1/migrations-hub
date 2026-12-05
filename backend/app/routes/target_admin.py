"""Cadastro dos bancos de cada escopo (tela de Gestão, aba Escopos). Só gestor (`can_manage_users`).

O banco pertence a um escopo cadastrado (`client` = o nome do escopo, ver app/routes/scope_admin.py) e recebe as
versões do whitelabel e as do escopo dele no deploy.

- `GET /admin/target-databases`: os bancos, com a conexão (sem a senha).
- `POST /admin/target-databases`: cadastra num escopo que existe. A senha é cifrada (HUB_SECRETS_KEY) e nunca volta.
- `PATCH /admin/target-databases/{id}`: muda a conexão (senha só se vier) ou desativa/reativa.

O hub nunca conecta no banco pela API: quem conecta é o deployer.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection, errors
from pydantic import BaseModel, Field

from .. import secrets
from ..auth import require_manager
from ..db import get_conn

router = APIRouter(prefix="/admin/target-databases", tags=["target-admin"])

COLS = """t.id, t.client, t.environment, t.wave, t.is_active, t.host, t.port, t.dbname AS database, t.username,
          t.password_enc IS NOT NULL AS has_password, t.connection_ref IS NOT NULL AND t.host IS NULL AS from_env,
          t.created_at"""

Name = Field(pattern=r"^[a-z0-9_-]+$", min_length=1, max_length=40)
Host = Field(pattern=r"^[A-Za-z0-9._-]+$", min_length=1, max_length=253)


class TargetCreate(BaseModel):
    client: str = Name
    environment: Literal["dev", "stg", "prod"]
    host: str = Host
    port: int = Field(default=5432, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=63)
    username: str = Field(min_length=1, max_length=63)
    password: str = Field(min_length=1, max_length=500)


class TargetUpdate(BaseModel):
    host: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._-]+$", min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = Field(default=None, min_length=1, max_length=63)
    username: str | None = Field(default=None, min_length=1, max_length=63)
    password: str | None = Field(default=None, min_length=1, max_length=500)
    is_active: bool | None = None


def _get(conn: Connection, target_id: int) -> dict[str, Any]:
    row = conn.execute(f"SELECT {COLS} FROM target_databases t WHERE t.id = %s", (target_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Banco de destino {target_id} não encontrado.")
    return row


def _encrypt(password: str) -> bytes:
    try:
        return secrets.encrypt(password)
    except secrets.SecretsError as e:
        raise HTTPException(409, f"{e}. Configure a chave no servidor antes de cadastrar bancos.")


@router.get("")
def list_targets(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    rows = conn.execute(f"SELECT {COLS} FROM target_databases t ORDER BY t.is_active DESC, t.client, "
                        "array_position(ARRAY['dev', 'stg', 'prod'], t.environment), t.id").fetchall()
    return {"items": rows}


@router.post("", status_code=201)
def create_target(body: TargetCreate, user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    if not conn.execute("SELECT 1 FROM scopes WHERE name = %s", (body.client,)).fetchone():
        raise HTTPException(409, f"O escopo {body.client} não existe: cadastre o escopo (com a v0) antes.")
    try:
        row = conn.execute(
            """INSERT INTO target_databases (client, environment, host, port, dbname, username, password_enc, created_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (body.client, body.environment, body.host, body.port, body.database, body.username,
             _encrypt(body.password), user["id"])).fetchone()
    except errors.UniqueViolation:
        raise HTTPException(409, f"Já existe o banco {body.client}/{body.environment}.")
    return _get(conn, row["id"])


@router.patch("/{target_id}")
def update_target(target_id: int, body: TargetUpdate, user=Depends(require_manager),
                  conn: Connection = Depends(get_conn, scope="function")):
    current = _get(conn, target_id)
    if current["from_env"] and any(v is not None for v in (body.host, body.port, body.database, body.username)):
        raise HTTPException(409, "Este banco usa a conexão das variáveis de ambiente (connection_ref) e não é editado aqui.")
    sets, args = [], []
    for col, value in (("host", body.host), ("port", body.port), ("dbname", body.database), ("username", body.username),
                       ("is_active", body.is_active)):
        if value is not None:
            sets.append(f"{col} = %s")
            args.append(value)
    if body.password is not None:
        sets.append("password_enc = %s")
        args.append(_encrypt(body.password))
    if sets:
        conn.execute(f"UPDATE target_databases SET {', '.join(sets)} WHERE id = %s", (*args, target_id))
    return _get(conn, target_id)
