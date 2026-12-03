"""Tokens pessoais da integração com IA (tela "Integrar ao Claude").

- `GET /me/tokens`, `POST /me/tokens`, `DELETE /me/tokens/{id}`: cada pessoa vê, cria e revoga os seus. O token
  só aparece na resposta do POST.
- `GET /tokens` e `DELETE /tokens/{id}`: o gestor vê e revoga os tokens ativos de todo mundo.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection
from pydantic import BaseModel, Field

from .. import tokens
from ..auth import current_user, require_manager
from ..db import get_conn

router = APIRouter(tags=["tokens"])

TOKEN_COLS = "t.id, t.name, t.token_prefix, t.created_at, t.expires_at, t.last_used_at, t.revoked_at"


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    expires_in_days: int | None = Field(default=90, ge=1, le=365)


def _no_impersonation(user: dict[str, Any]) -> None:
    # O token é da pessoa de verdade: criar ou revogar "como outra pessoa" misturaria os donos.
    if user.get("impersonated_by"):
        raise HTTPException(409, "Volte a ser você mesmo para gerenciar tokens (você está usando o hub como outra pessoa).")


@router.get("/me/tokens")
def my_tokens(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    rows = conn.execute(f"SELECT {TOKEN_COLS} FROM api_tokens t WHERE t.user_id = %s AND t.revoked_at IS NULL "
                        "ORDER BY t.id DESC", (user["id"],)).fetchall()
    return {"items": rows}


@router.post("/me/tokens", status_code=201)
def create_my_token(body: TokenCreate, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    _no_impersonation(user)
    if user["role"] == "viewer" or not user["can_create"]:
        raise HTTPException(403, "A integração com IA cria requisições: precisa da permissão de criar (can_create).")
    token, row = tokens.create(conn, user["id"], body.name, body.expires_in_days)
    return {**row, "token": token}


@router.delete("/me/tokens/{token_id}", status_code=204)
def revoke_my_token(token_id: int, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    _no_impersonation(user)
    if conn.execute("UPDATE api_tokens SET revoked_at = now() WHERE id = %s AND user_id = %s AND revoked_at IS NULL "
                    "RETURNING id", (token_id, user["id"])).fetchone() is None:
        raise HTTPException(404, "Token não encontrado.")


@router.get("/tokens")
def all_tokens(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    rows = conn.execute(f"""SELECT {TOKEN_COLS}, u.github_login AS owner_login FROM api_tokens t
                            JOIN users u ON u.id = t.user_id WHERE t.revoked_at IS NULL ORDER BY t.id DESC""").fetchall()
    return {"items": rows}


@router.delete("/tokens/{token_id}", status_code=204)
def revoke_token(token_id: int, user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    if conn.execute("UPDATE api_tokens SET revoked_at = now() WHERE id = %s AND revoked_at IS NULL RETURNING id",
                    (token_id,)).fetchone() is None:
        raise HTTPException(404, "Token não encontrado.")
