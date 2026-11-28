"""Sessão do hub e rotas de login.

A sessão é um cookie `hub_session` assinado com HMAC (`<user_id>.<expira_em>.<assinatura>`).
Nenhum token do GitHub é guardado. Em `HUB_AUTH_MODE=dev`, o login entra direto com o usuário
semeado de `HUB_DEV_USER_GITHUB_ID`; o login real com GitHub App fica para um card próprio.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from psycopg import Connection

from .db import get_conn

COOKIE = "hub_session"
router = APIRouter(prefix="/auth", tags=["auth"])


def _sign(secret: str, payload: str) -> str:
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_session(secret: str, user_id: int, hours: int) -> str:
    payload = f"{user_id}.{int(time.time()) + hours * 3600}"
    return f"{payload}.{_sign(secret, payload)}"


def read_session(secret: str, value: str | None) -> int | None:
    """Devolve o user_id se o cookie é válido e não expirou."""
    if not value or value.count(".") != 2:
        return None
    user_id, expires, sig = value.split(".")
    if not hmac.compare_digest(sig, _sign(secret, f"{user_id}.{expires}")):
        return None
    if not (user_id.isdigit() and expires.isdigit()) or int(expires) < time.time():
        return None
    return int(user_id)


def current_user(request: Request, conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    settings = request.app.state.settings
    user_id = read_session(settings.session_secret, request.cookies.get(COOKIE))
    if user_id is None:
        raise HTTPException(401, "Sem sessão ou sessão expirada.")
    user = conn.execute(
        "SELECT id, github_id, github_login, name, role, can_approve, is_active FROM users WHERE id = %s",
        (user_id,),
    ).fetchone()
    if user is None:
        raise HTTPException(401, "Sem sessão ou sessão expirada.")
    if not user["is_active"]:
        raise HTTPException(403, "Usuário inativo. Peça acesso ao DBA.")
    return user


def _set_cookie(response: Response, request: Request, value: str) -> None:
    s = request.app.state.settings
    response.set_cookie(COOKIE, value, max_age=s.session_hours * 3600, httponly=True,
                        secure=s.cookie_secure, samesite="strict", path="/")


@router.get("/github/login")
def start_login(request: Request, github_id: int | None = None, conn: Connection = Depends(get_conn, scope="function")):
    """Modo dev: entra como `github_id` (se veio na URL) ou como `HUB_DEV_USER_GITHUB_ID`."""
    s = request.app.state.settings
    if s.auth_mode != "dev":
        raise HTTPException(501, "Login com GitHub ainda não implementado; use HUB_AUTH_MODE=dev.")
    github_id = github_id if github_id is not None else s.dev_user_github_id
    if github_id is None:
        raise HTTPException(500, "HUB_DEV_USER_GITHUB_ID não configurado.")
    user = conn.execute(
        "SELECT id, is_active FROM users WHERE github_id = %s", (github_id,)
    ).fetchone()
    if user is None or not user["is_active"]:
        raise HTTPException(403, "Usuário de dev não cadastrado ou inativo. Rode o seed de dev.")
    response = RedirectResponse(s.front_url, status_code=302)
    _set_cookie(response, request, make_session(s.session_secret, user["id"], s.session_hours))
    return response


@router.get("/dev-users")
def dev_users(request: Request, conn: Connection = Depends(get_conn, scope="function")):
    """Modo dev: usuários ativos, para o seletor de usuário do front. Fora do modo dev, 404."""
    if request.app.state.settings.auth_mode != "dev":
        raise HTTPException(404, "Só existe em HUB_AUTH_MODE=dev.")
    rows = conn.execute("""SELECT github_id, github_login, name, role, can_approve FROM users
                           WHERE is_active ORDER BY github_id""").fetchall()
    return {"items": rows}


@router.get("/github/callback")
def finish_login():
    raise HTTPException(501, "Login com GitHub ainda não implementado.")


@router.post("/logout", status_code=204)
def logout(request: Request, user: dict = Depends(current_user)):
    response = Response(status_code=204)
    s = request.app.state.settings
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")
    return response
