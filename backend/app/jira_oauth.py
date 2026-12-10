"""Conectar a conta do Jira de cada pessoa: OAuth 2.0 da Atlassian ("3LO"), escopos só de leitura.

O app OAuth é criado uma vez em developer.atlassian.com (HUB_JIRA_CLIENT_ID e HUB_JIRA_CLIENT_SECRET). O access token
vale 1 hora; o refresh token gira a cada renovação (o novo substitui o antigo), por isso a renovação grava na hora.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx

AUTHORIZE_URL = "https://auth.atlassian.com/authorize"
TOKEN_URL = "https://auth.atlassian.com/oauth/token"
RESOURCES_URL = "https://api.atlassian.com/oauth/token/accessible-resources"
API = "https://api.atlassian.com/ex/jira"
SCOPES = "read:jira-work read:jira-user offline_access"


class OAuthError(Exception):
    """A Atlassian recusou ou não respondeu. A mensagem vai para o log, nunca para o usuário."""


class Expired(OAuthError):
    """O refresh token não vale mais (a pessoa revogou o acesso, ou ficou 90 dias sem usar): conectar de novo."""


def authorize_url(client_id: str, redirect_uri: str, state: str) -> str:
    query = {"audience": "api.atlassian.com", "client_id": client_id, "scope": SCOPES, "redirect_uri": redirect_uri,
             "state": state, "response_type": "code", "prompt": "consent"}
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def _token(http: httpx.Client, body: dict[str, str]) -> dict[str, Any]:
    try:
        r = http.post(TOKEN_URL, json=body, headers={"Accept": "application/json"})
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OAuthError(f"token: {type(e).__name__}") from e
    if r.status_code in (400, 401, 403) and body["grant_type"] == "refresh_token":
        raise Expired(f"refresh: {r.status_code} {data.get('error') if isinstance(data, dict) else ''}")
    if r.status_code != 200 or not isinstance(data, dict) or not data.get("access_token"):
        raise OAuthError(f"token: {r.status_code} {data.get('error') if isinstance(data, dict) else ''}")
    if not data.get("refresh_token"):
        raise OAuthError("token sem refresh_token (falta o escopo offline_access no app)")
    return {"access_token": data["access_token"], "refresh_token": data["refresh_token"],
            "expires_in": int(data.get("expires_in") or 3600)}


def exchange_code(http: httpx.Client, client_id: str, client_secret: str, code: str, redirect_uri: str) -> dict:
    return _token(http, {"grant_type": "authorization_code", "client_id": client_id, "client_secret": client_secret,
                         "code": code, "redirect_uri": redirect_uri})


def refresh(http: httpx.Client, client_id: str, client_secret: str, refresh_token: str) -> dict:
    return _token(http, {"grant_type": "refresh_token", "client_id": client_id, "client_secret": client_secret,
                         "refresh_token": refresh_token})


def cloud_id(http: httpx.Client, access_token: str, site_url: str) -> str | None:
    """O id do site do Jira da FENG entre os sites que a pessoa autorizou; None se ela não tem acesso a ele."""
    try:
        r = http.get(RESOURCES_URL, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
        sites = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OAuthError(f"accessible-resources: {type(e).__name__}") from e
    if r.status_code != 200 or not isinstance(sites, list):
        raise OAuthError(f"accessible-resources: {r.status_code}")
    want = site_url.rstrip("/").lower()
    for s in sites:
        if isinstance(s, dict) and str(s.get("url", "")).rstrip("/").lower() == want and s.get("id"):
            return str(s["id"])
    return None
