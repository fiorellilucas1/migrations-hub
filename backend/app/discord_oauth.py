"""Vincular a conta do Discord: as duas chamadas que o callback faz ao Discord (OAuth2, escopo identify).

O token da pessoa só vive dentro do callback: serve para ler o ID e o nome dela no Discord e é descartado.
"""
from __future__ import annotations

from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://discord.com/oauth2/authorize"
TOKEN_URL = "https://discord.com/api/v10/oauth2/token"
API = "https://discord.com/api/v10"
TIMEOUT = 10.0


class DiscordError(Exception):
    """O Discord recusou ou não respondeu. A mensagem vai para o log, nunca para o usuário."""


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    query = {"response_type": "code", "client_id": client_id, "scope": "identify", "redirect_uri": redirect_uri,
             "state": state, "prompt": "none"}
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str) -> str:
    try:
        r = httpx.post(TOKEN_URL, auth=(client_id, client_secret), timeout=TIMEOUT, data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise DiscordError(f"troca do code: {e}") from e
    token = body.get("access_token") if isinstance(body, dict) else None
    if r.status_code != 200 or not token:
        raise DiscordError(f"troca do code: {r.status_code} {body.get('error') if isinstance(body, dict) else ''}")
    return token


def get_user(token: str) -> dict:
    """{id, username} de quem autorizou. `username` é o nome global, se houver, senão o de usuário."""
    try:
        r = httpx.get(f"{API}/users/@me", headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise DiscordError(f"GET /users/@me: {e}") from e
    if r.status_code != 200 or not isinstance(body, dict) or not str(body.get("id", "")).isdigit():
        raise DiscordError(f"GET /users/@me: {r.status_code}")
    return {"id": str(body["id"]), "username": body.get("username") or body.get("global_name") or body["id"]}
