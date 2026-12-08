"""Conta do Discord de cada pessoa (página Integrações), para os avisos por DM.

- `GET /me/discord`: se o vínculo está ligado no hub e qual conta está vinculada.
- `GET /me/discord/link`: manda para a autorização do Discord (OAuth2, escopo identify).
- `GET /me/discord/callback`: volta do Discord, grava o ID da conta e volta para `/integrar?discord=<resultado>`.
- `DELETE /me/discord`: desvincula.

A volta do Discord é uma navegação de outro site, então o cookie de sessão (SameSite=Strict) não chega no
callback. Quem está vinculando vai no próprio `state`, assinado com o segredo da sessão, num cookie Lax.
"""
from __future__ import annotations

import hmac
import logging
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from psycopg import Connection

from .. import discord_oauth
from ..auth import _sign, current_user
from ..db import get_conn

router = APIRouter(tags=["users"])
log = logging.getLogger("hub.discord")

STATE_COOKIE = "hub_discord_state"
STATE_MINUTES = 10
CALLBACK_PATH = "/api/v1/me/discord/callback"


def _configured(request: Request) -> bool:
    s = request.app.state.settings
    return bool(s.discord_client_id and s.discord_client_secret and s.discord_redirect_uri)


def make_state(secret: str, user_id: int) -> str:
    payload = f"{user_id}.{int(time.time()) + STATE_MINUTES * 60}.{secrets.token_urlsafe(16)}"
    return f"{payload}.{_sign(secret, 'discord.' + payload)}"


def read_state(secret: str, value: str | None) -> int | None:
    """O user_id de quem começou o vínculo, se o state é válido e não expirou."""
    if not value or value.count(".") != 3:
        return None
    user_id, expires, nonce, sig = value.split(".")
    if not hmac.compare_digest(sig, _sign(secret, f"discord.{user_id}.{expires}.{nonce}")):
        return None
    if not (user_id.isdigit() and expires.isdigit()) or int(expires) < time.time():
        return None
    return int(user_id)


def _back(request: Request, result: str) -> RedirectResponse:
    s = request.app.state.settings
    response = RedirectResponse(f"{s.front_url.rstrip('/')}/integrar?discord={result}", status_code=302)
    response.delete_cookie(STATE_COOKIE, path=CALLBACK_PATH, httponly=True, secure=s.cookie_secure, samesite="lax")
    return response


def _no_impersonation(user: dict[str, Any]) -> None:
    # A conta do Discord é da pessoa de verdade: vincular "como outra pessoa" mandaria a DM de um para o outro.
    if user.get("impersonated_by"):
        raise HTTPException(409, "Volte a ser você mesmo para vincular o Discord (você está usando o hub como outra pessoa).")


@router.get("/me/discord")
def my_discord(request: Request, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    row = conn.execute("SELECT discord_user_id, discord_username, discord_linked_at FROM users WHERE id = %s",
                       (user["id"],)).fetchone()
    return {"configured": _configured(request), "linked": row["discord_user_id"] is not None,
            "username": row["discord_username"], "linked_at": row["discord_linked_at"]}


@router.get("/me/discord/link")
def start_link(request: Request, user=Depends(current_user)):
    _no_impersonation(user)
    if not _configured(request):
        raise HTTPException(404, "O vínculo com o Discord não está configurado neste hub.")
    s = request.app.state.settings
    state = make_state(s.session_secret, user["id"])
    response = RedirectResponse(discord_oauth.authorize_url(s.discord_client_id, s.discord_redirect_uri, state),
                                status_code=302)
    # Lax, não Strict: o cookie precisa voltar na navegação que vem do Discord para o callback.
    response.set_cookie(STATE_COOKIE, state, max_age=STATE_MINUTES * 60, httponly=True, secure=s.cookie_secure,
                        samesite="lax", path=CALLBACK_PATH)
    return response


@router.get("/me/discord/callback")
def finish_link(request: Request, code: str | None = None, state: str | None = None, error: str | None = None,
                conn: Connection = Depends(get_conn, scope="function")):
    """Toda saída volta para `/integrar?discord=<ok|cancelado|state|erro|em_uso>`."""
    if not _configured(request):
        raise HTTPException(404, "O vínculo com o Discord não está configurado neste hub.")
    s = request.app.state.settings
    if error:
        return _back(request, "cancelado")
    expected = request.cookies.get(STATE_COOKIE)
    user_id = read_state(s.session_secret, state)
    if not (code and state and expected and hmac.compare_digest(state, expected)) or user_id is None:
        return _back(request, "state")
    try:
        token = discord_oauth.exchange_code(s.discord_client_id, s.discord_client_secret, code, s.discord_redirect_uri)
        account = discord_oauth.get_user(token)
    except discord_oauth.DiscordError as e:
        log.warning("vínculo com o Discord falhou: %s", e)
        return _back(request, "erro")
    other = conn.execute("SELECT github_login FROM users WHERE discord_user_id = %s AND id <> %s",
                         (account["id"], user_id)).fetchone()
    if other is not None:
        log.warning("conta do Discord %s já vinculada a %s", account["id"], other["github_login"])
        return _back(request, "em_uso")
    row = conn.execute("""UPDATE users SET discord_user_id = %s, discord_username = %s, discord_linked_at = now(),
                                         discord_dm_blocked_warned_at = NULL
                          WHERE id = %s AND is_active RETURNING github_login""",
                       (account["id"], account["username"], user_id)).fetchone()
    if row is None:
        return _back(request, "erro")
    log.info("discord vinculado: %s → %s", row["github_login"], account["username"])
    return _back(request, "ok")


@router.delete("/me/discord", status_code=204)
def unlink(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    _no_impersonation(user)
    conn.execute("""UPDATE users SET discord_user_id = NULL, discord_username = NULL, discord_linked_at = NULL,
                                     discord_dm_blocked_warned_at = NULL WHERE id = %s""", (user["id"],))
    return Response(status_code=204)
