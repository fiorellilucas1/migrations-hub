"""Login pelo GitHub: as três chamadas que o callback faz ao GitHub.

Funciona igual para GitHub App e OAuth App (mesmo fluxo web de autorização). O token do usuário só vive
dentro do callback: é usado para ler quem é a pessoa e se ela é membro da org, e é descartado.
"""
from __future__ import annotations

import logging
from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
TOKEN_URL = "https://github.com/login/oauth/access_token"
API = "https://api.github.com"
TIMEOUT = 10.0
log = logging.getLogger("hub.auth")


class GitHubError(Exception):
    """O GitHub recusou ou não respondeu. A mensagem vai para o log, nunca para o usuário."""


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    # read:org: o OAuth App precisa dele para ler a filiação na org. O GitHub App ignora e usa a
    # permissão "Members: read" da instalação na org.
    query = {"client_id": client_id, "redirect_uri": redirect_uri, "state": state, "scope": "read:org",
             "allow_signup": "false"}
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def exchange_code(client_id: str, client_secret: str, code: str, redirect_uri: str) -> str:
    try:
        r = httpx.post(TOKEN_URL, headers={"Accept": "application/json"}, timeout=TIMEOUT, data={
            "client_id": client_id, "client_secret": client_secret, "code": code, "redirect_uri": redirect_uri})
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubError(f"troca do code: {e}") from e
    token = body.get("access_token") if isinstance(body, dict) else None
    if r.status_code != 200 or not token:
        raise GitHubError(f"troca do code: {r.status_code} {body.get('error') if isinstance(body, dict) else ''}")
    return token


def get_user(token: str) -> dict:
    """{id, login, name} de quem autorizou."""
    try:
        r = httpx.get(f"{API}/user", headers=_headers(token), timeout=TIMEOUT)
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubError(f"GET /user: {e}") from e
    if r.status_code != 200 or not isinstance(body.get("id"), int):
        raise GitHubError(f"GET /user: {r.status_code}")
    return {"id": body["id"], "login": body["login"], "name": body.get("name")}


def is_active_member(token: str, org: str) -> bool:
    """True se a pessoa é membro ativo da org (convite pendente não conta).

    404/403: não é membro, ou o app não enxerga a org (GitHub App não instalado nela, ou OAuth App sem
    read:org). Nos dois casos a pessoa não entra.
    """
    try:
        r = httpx.get(f"{API}/user/memberships/orgs/{org}", headers=_headers(token), timeout=TIMEOUT)
    except httpx.HTTPError as e:
        raise GitHubError(f"GET /user/memberships/orgs: {e}") from e
    if r.status_code in (403, 404):
        log.warning("org %s: GET /user/memberships/orgs respondeu %s (não é membro, ou o app não está instalado na org "
                    "com Members: read)", org, r.status_code)
        return False
    if r.status_code != 200:
        raise GitHubError(f"GET /user/memberships/orgs: {r.status_code}")
    state = r.json().get("state")
    if state != "active":
        log.warning("org %s: filiação com state=%s (convite não aceito?)", org, state)
    return state == "active"
