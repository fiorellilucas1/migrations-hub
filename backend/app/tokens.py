"""Tokens pessoais para a integração com IA (servidor MCP).

O token tem o formato `hub_<43 caracteres>` e aparece uma única vez, na criação. O banco guarda só o
SHA-256 dele (`api_tokens.token_hash`) e um prefixo para a pessoa reconhecer o token na lista. Quem usa o
token age como o dono, com as permissões dele, conferidas a cada chamada (ativo e, no modo github, ainda na
org). Não existe "entrar como" por token.
"""
from __future__ import annotations

import hashlib
import secrets
from typing import Any

from psycopg import Connection

from . import org_check
from .auth import INACTIVE, OUT_OF_ORG, USER_COLS

PREFIX = "hub_"
SHOWN = 12  # caracteres do começo do token que ficam visíveis na lista (hub_ + 8)


class TokenError(Exception):
    """Token recusado. `status` é o HTTP equivalente (401 sem token válido, 403 sem acesso)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def new_token() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def bearer(authorization: str | None) -> str | None:
    """O token do cabeçalho `Authorization: Bearer <token>`, ou None."""
    if not authorization:
        return None
    kind, _, value = authorization.partition(" ")
    return value.strip() if kind.lower() == "bearer" and value.strip() else None


def create(conn: Connection, user_id: int, name: str, expires_in_days: int | None) -> tuple[str, dict[str, Any]]:
    token = new_token()
    row = conn.execute(
        """INSERT INTO api_tokens (user_id, name, token_hash, token_prefix, expires_at)
           VALUES (%s, %s, %s, %s, CASE WHEN %s::int IS NULL THEN NULL ELSE now() + make_interval(days => %s::int) END)
           RETURNING id, name, token_prefix, created_at, expires_at, last_used_at, revoked_at""",
        (user_id, name.strip(), token_hash(token), token[:SHOWN], expires_in_days, expires_in_days)).fetchone()
    return token, row


def user_for(conn: Connection, app_state: Any, token: str | None) -> dict[str, Any]:
    """O dono do token, conferido. Marca o último uso. Levanta TokenError se o token não vale."""
    if not token or not token.startswith(PREFIX):
        raise TokenError(401, "Falta o token do hub (Authorization: Bearer hub_...). Gere um em Integrar ao Claude.")
    row = conn.execute(
        """SELECT id AS token_id, user_id FROM api_tokens
           WHERE token_hash = %s AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())""",
        (token_hash(token),)).fetchone()
    if row is None:
        raise TokenError(401, "Token do hub inválido, revogado ou expirado. Gere outro em Integrar ao Claude.")
    user = conn.execute(f"SELECT {USER_COLS} FROM users WHERE id = %s", (row["user_id"],)).fetchone()
    if user is None:
        raise TokenError(401, "Token do hub inválido.")
    if not user["is_active"]:
        raise TokenError(403, INACTIVE)
    settings = app_state.settings
    if settings.auth_mode == "github" and not user["is_bootstrap"] and not org_check.still_member(app_state, user):
        raise TokenError(403, OUT_OF_ORG.format(org=settings.github_org))
    conn.execute("UPDATE api_tokens SET last_used_at = now() WHERE id = %s", (row["token_id"],))
    return {**user, "impersonated_by": None, "token_id": row["token_id"]}
