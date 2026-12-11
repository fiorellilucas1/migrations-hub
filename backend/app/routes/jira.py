"""Jira da FENG: a demanda de cada requisição. Só leitura.

Cada pessoa conecta a própria conta do Jira (Integrações → Jira, OAuth 2.0 da Atlassian) e busca as demandas com
ela. A conta de serviço do hub (`HUB_JIRA_EMAIL`/`HUB_JIRA_API_TOKEN`), se existir, só confere a demanda colada
por quem ainda não conectou.

- `GET /jira`: o que está ligado no hub e a conta de quem chama.
- `GET /jira/issues?q=&mine=&cursor=`: uma página da busca do modal (conta da pessoa). `mine=true` é a aba
  "Suas demandas"; sem texto, a aba de busca mostra as que a pessoa abriu por último no Jira.
- `GET /jira/issues/{key}`: uma demanda com o status de agora (60 s de cache), para os detalhes da requisição.
- `GET /jira/issues/{key}/details`: a demanda inteira para a gaveta dos detalhes (descrição, comentários, épico e,
  se ela é um épico, as demandas dele), 60 s de cache.
- `GET /jira/icon?path=`: o ícone do tipo da demanda, como o Jira mostra.
- `GET /jira/avatar?url=`: a foto de perfil de quem aparece na demanda (só endereços de foto da Atlassian).
- `GET /me/jira/link`, `GET /me/jira/callback`, `DELETE /me/jira`: conectar e desconectar a conta.

`issue_for_link` é o que criar e corrigir usam para conferir a demanda e copiar o título dela.
"""
from __future__ import annotations

import hmac
import logging
import secrets as pysecrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse

from .. import jira_oauth, secrets
from ..auth import _sign, current_user
from ..db import own_connection
from ..jira_api import KEY_RE, TIMEOUT, Jira, JiraError, avatar_url, fetch_avatar

router = APIRouter(prefix="/jira", tags=["jira"])
me_router = APIRouter(tags=["users"])
log = logging.getLogger("hub.jira")

CACHE_SECONDS = 60
ICON_CACHE_MAX = 300
REFRESH_MARGIN = timedelta(seconds=90)
STATE_COOKIE = "hub_jira_state"
STATE_MINUTES = 10
CALLBACK_PATH = "/api/v1/me/jira/callback"
CONNECT_HINT = "Conecte sua conta do Jira em Integrações → Jira."


# ---------- o que está ligado ----------

def oauth_configured(app: FastAPI) -> bool:
    s = app.state.settings
    return bool(s.jira_base_url and s.jira_client_id and s.jira_client_secret and s.jira_redirect_uri)


def service_configured(app: FastAPI) -> bool:
    s = app.state.settings
    return bool(s.jira_base_url and s.jira_email and s.jira_api_token)


def configured(app: FastAPI) -> bool:
    """Com o Jira ligado no hub, toda requisição nova precisa da demanda."""
    return oauth_configured(app) or service_configured(app)


def required(app: FastAPI) -> bool:
    return configured(app)


def issue_url(app: FastAPI, key: str) -> str:
    return f"{app.state.settings.jira_base_url}/browse/{key}"


# ---------- clientes ----------

def _http(app: FastAPI) -> httpx.Client:
    """O httpx.Client fica em app.state (os testes trocam por um httpx.MockTransport)."""
    if getattr(app.state, "jira_http", None) is None:
        app.state.jira_http = httpx.Client(timeout=TIMEOUT)
    return app.state.jira_http


def service_client(app: FastAPI) -> Jira | None:
    if not service_configured(app):
        return None
    s = app.state.settings
    return Jira(s.jira_base_url, s.jira_base_url, _http(app), basic=(s.jira_email, s.jira_api_token))


def _user_jira(app: FastAPI, cloud: str, token: str) -> Jira:
    return Jira(f"{jira_oauth.API}/{cloud}", app.state.settings.jira_base_url, _http(app), bearer=token)


def user_client(app: FastAPI, user_id: int) -> Jira | None:
    """O cliente com a conta da pessoa, renovando o token quando está para vencer. None se ela não conectou.

    Usa uma conexão própria, fora do pool e com commit na hora: o refresh token gira, e perder o novo (num rollback da
    requisição HTTP) desconectaria a pessoa. Fora do pool porque a requisição já segura uma conexão dele (db.own_connection)."""
    if not oauth_configured(app):
        return None
    s = app.state.settings
    try:
        with own_connection(s.database_url) as c:
            row = c.execute("SELECT cloud_id, access_token, expires_at FROM jira_accounts WHERE user_id = %s",
                            (user_id,)).fetchone()
            if row is None:
                return None
            if row["expires_at"] - REFRESH_MARGIN > datetime.now(timezone.utc):
                return _user_jira(app, row["cloud_id"], secrets.decrypt(row["access_token"]))
            # Renova com a linha travada: duas abas renovando juntas usariam o mesmo refresh token.
            row = c.execute("SELECT cloud_id, access_token, refresh_token, expires_at FROM jira_accounts "
                            "WHERE user_id = %s FOR UPDATE", (user_id,)).fetchone()
            if row is None:
                return None
            if row["expires_at"] - REFRESH_MARGIN > datetime.now(timezone.utc):
                return _user_jira(app, row["cloud_id"], secrets.decrypt(row["access_token"]))
            try:
                tok = jira_oauth.refresh(_http(app), s.jira_client_id, s.jira_client_secret,
                                         secrets.decrypt(row["refresh_token"]))
            except jira_oauth.Expired as e:
                log.info("conexão com o Jira do usuário %s expirou: %s", user_id, e)
                c.execute("DELETE FROM jira_accounts WHERE user_id = %s", (user_id,))
                c.commit()
                raise HTTPException(409, f"Sua conexão com o Jira expirou. {CONNECT_HINT}")
            except jira_oauth.OAuthError as e:
                log.warning("renovar o token do Jira do usuário %s falhou: %s", user_id, e)
                raise HTTPException(502, "A Atlassian não respondeu. Tente de novo.")
            c.execute("UPDATE jira_accounts SET access_token = %s, refresh_token = %s, expires_at = %s "
                      "WHERE user_id = %s",
                      (secrets.encrypt(tok["access_token"]), secrets.encrypt(tok["refresh_token"]),
                       datetime.now(timezone.utc) + timedelta(seconds=tok["expires_in"]), user_id))
            return _user_jira(app, row["cloud_id"], tok["access_token"])
    except secrets.SecretsError as e:
        raise HTTPException(503, f"Não dá para usar a conta do Jira: {e}")


def any_client(app: FastAPI, user_id: int) -> Jira | None:
    """A conta da pessoa; sem ela, a conta de serviço do hub."""
    return user_client(app, user_id) or service_client(app)


def _error(e: Exception, personal: bool) -> HTTPException:
    if isinstance(e, JiraError) and e.status == 401:
        return HTTPException(409 if personal else 502, f"O Jira recusou sua conexão. {CONNECT_HINT}" if personal
                             else "O Jira recusou a conta do hub: confira HUB_JIRA_EMAIL e HUB_JIRA_API_TOKEN.")
    if isinstance(e, JiraError) and e.status == 403:
        return HTTPException(502, "O Jira não deixou ler: a conta não tem permissão para isso.")
    if isinstance(e, JiraError) and e.status == 429:
        return HTTPException(502, "O Jira pediu para esperar um pouco (limite de requisições). Tente de novo.")
    if isinstance(e, httpx.HTTPError):
        return HTTPException(502, f"Não deu para falar com o Jira: {type(e).__name__}.")
    return HTTPException(502, f"O Jira recusou a consulta: {e}")


def issue_for_link(app: FastAPI, user_id: int, key: str) -> dict[str, Any]:
    """A demanda que vai ser vinculada: confere que existe no Jira (400 se não). O título gravado é o do Jira."""
    jira = user_client(app, user_id)
    personal = jira is not None
    jira = jira or service_client(app)
    if jira is None:
        raise HTTPException(400, "Para vincular a demanda, conecte sua conta do Jira em Integrações → Jira.")
    try:
        issue = jira.issue(key)
    except (JiraError, httpx.HTTPError) as e:
        raise _error(e, personal)
    if issue is None:
        who = "sua conta" if personal else "a conta do hub"
        raise HTTPException(400, f"A demanda {key.upper()} não existe no Jira (ou {who} não enxerga).")
    return issue


# ---------- rotas ----------

@router.get("")
def jira_status(request: Request, user=Depends(current_user)):
    app = request.app
    account = None
    if oauth_configured(app):
        with own_connection(app.state.settings.database_url) as c:
            row = c.execute("SELECT display_name, email, linked_at FROM jira_accounts WHERE user_id = %s",
                            (user["id"],)).fetchone()
        if row:
            account = {"name": row["display_name"], "email": row["email"], "linked_at": row["linked_at"]}
    return {"configured": configured(app), "required": required(app),
            "base_url": app.state.settings.jira_base_url or None,
            "can_connect": oauth_configured(app), "can_paste": service_configured(app),
            "connected": account is not None, "account": account}


@router.get("/issues")
def search_issues(request: Request, q: str = Query("", max_length=500), mine: bool = False,
                  cursor: str | None = Query(None, max_length=2000), user=Depends(current_user)):
    jira = user_client(request.app, user["id"])
    if jira is None:
        raise HTTPException(409, "Para buscar demandas, conecte sua conta do Jira em Integrações → Jira.")
    try:
        return jira.search(q, mine=mine, cursor=cursor)
    except (JiraError, httpx.HTTPError) as e:
        raise _error(e, True)


@router.get("/issues/{key}")
def get_issue(key: str, request: Request, user=Depends(current_user)):
    if not KEY_RE.match(key):
        raise HTTPException(400, f"{key} não é uma chave do Jira (ex.: DB-312).")
    app, key, now = request.app, key.upper(), time.monotonic()
    if getattr(app.state, "jira_cache", None) is None:
        app.state.jira_cache = {}
    cache: dict[tuple[int, str], tuple[float, dict]] = app.state.jira_cache
    hit = cache.get((user["id"], key))
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    jira = user_client(app, user["id"])
    personal = jira is not None
    jira = jira or service_client(app)
    if jira is None:
        raise HTTPException(409, "Para ver a demanda, conecte sua conta do Jira em Integrações → Jira.")
    try:
        issue = jira.issue(key)
    except (JiraError, httpx.HTTPError) as e:
        raise _error(e, personal)
    if issue is None:
        raise HTTPException(404, f"A demanda {key} não existe no Jira (ou a conta não enxerga).")
    cache[(user["id"], key)] = (now, issue)
    return issue


@router.get("/issues/{key}/details")
def get_issue_details(key: str, request: Request, user=Depends(current_user)):
    if not KEY_RE.match(key):
        raise HTTPException(400, f"{key} não é uma chave do Jira (ex.: DB-312).")
    app, key, now = request.app, key.upper(), time.monotonic()
    if getattr(app.state, "jira_details", None) is None:
        app.state.jira_details = {}
    cache: dict[tuple[int, str], tuple[float, dict]] = app.state.jira_details
    hit = cache.get((user["id"], key))
    if hit and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    jira = user_client(app, user["id"])
    personal = jira is not None
    jira = jira or service_client(app)
    if jira is None:
        raise HTTPException(409, "Para ver a demanda, conecte sua conta do Jira em Integrações → Jira.")
    try:
        issue = jira.details(key)
    except (JiraError, httpx.HTTPError) as e:
        raise _error(e, personal)
    if issue is None:
        raise HTTPException(404, f"A demanda {key} não existe no Jira (ou a conta não enxerga).")
    if len(cache) >= ICON_CACHE_MAX:
        cache.clear()
    cache[(user["id"], key)] = (now, issue)
    return issue


@router.get("/avatar")
def get_avatar(request: Request, url: str = Query(..., max_length=1000), user=Depends(current_user)):
    if not avatar_url(url):
        raise HTTPException(404, "Foto fora dos endereços da Atlassian.")
    app = request.app
    if getattr(app.state, "jira_avatars", None) is None:
        app.state.jira_avatars = {}
    avatars: dict[str, tuple[bytes, str]] = app.state.jira_avatars
    if url not in avatars:
        try:
            data, kind = fetch_avatar(_http(app), url)
        except JiraError as e:
            raise HTTPException(404 if e.status in (400, 404) else 502, "Foto indisponível.")
        except httpx.HTTPError:
            raise HTTPException(502, "Foto indisponível.")
        if len(avatars) >= ICON_CACHE_MAX:
            avatars.clear()
        avatars[url] = (data, kind)
    data, kind = avatars[url]
    return Response(data, media_type=kind, headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@router.get("/icon")
def get_icon(request: Request, path: str = Query(..., max_length=500), user=Depends(current_user)):
    app = request.app
    if getattr(app.state, "jira_icons", None) is None:
        app.state.jira_icons = {}
    icons: dict[str, tuple[bytes, str]] = app.state.jira_icons
    if path not in icons:
        jira = any_client(app, user["id"])
        if jira is None:
            raise HTTPException(404, "Sem conta do Jira para buscar o ícone.")
        try:
            data, kind = jira.icon(path)
        except JiraError as e:
            raise HTTPException(404 if e.status in (400, 404) else 502, "Ícone indisponível.")
        except httpx.HTTPError:
            raise HTTPException(502, "Ícone indisponível.")
        if len(icons) >= ICON_CACHE_MAX:
            icons.clear()
        icons[path] = (data, kind)
    data, kind = icons[path]
    # O SVG vem do Jira: a CSP impede script se alguém abrir o endereço direto.
    return Response(data, media_type=kind, headers={
        "Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


# ---------- conectar a conta ----------

def make_state(secret: str, user_id: int) -> str:
    payload = f"{user_id}.{int(time.time()) + STATE_MINUTES * 60}.{pysecrets.token_urlsafe(16)}"
    return f"{payload}.{_sign(secret, 'jira.' + payload)}"


def read_state(secret: str, value: str | None) -> int | None:
    if not value or value.count(".") != 3:
        return None
    user_id, expires, nonce, sig = value.split(".")
    if not hmac.compare_digest(sig, _sign(secret, f"jira.{user_id}.{expires}.{nonce}")):
        return None
    if not (user_id.isdigit() and expires.isdigit()) or int(expires) < time.time():
        return None
    return int(user_id)


def _back(request: Request, result: str) -> RedirectResponse:
    s = request.app.state.settings
    response = RedirectResponse(f"{s.front_url.rstrip('/')}/integrar?aba=jira&jira={result}", status_code=302)
    response.delete_cookie(STATE_COOKIE, path=CALLBACK_PATH, httponly=True, secure=s.cookie_secure, samesite="lax")
    return response


def _no_impersonation(user: dict[str, Any]) -> None:
    if user.get("impersonated_by"):
        raise HTTPException(409, "Volte a ser você mesmo para conectar o Jira (você está usando o hub como outra pessoa).")


@me_router.get("/me/jira/link")
def start_link(request: Request, user=Depends(current_user)):
    _no_impersonation(user)
    if not oauth_configured(request.app):
        raise HTTPException(404, "A conexão com o Jira não está configurada neste hub.")
    s = request.app.state.settings
    state = make_state(s.session_secret, user["id"])
    response = RedirectResponse(jira_oauth.authorize_url(s.jira_client_id, s.jira_redirect_uri, state), status_code=302)
    # Lax, não Strict: o cookie precisa voltar na navegação que vem da Atlassian para o callback.
    response.set_cookie(STATE_COOKIE, state, max_age=STATE_MINUTES * 60, httponly=True, secure=s.cookie_secure,
                        samesite="lax", path=CALLBACK_PATH)
    return response


@me_router.get("/me/jira/callback")
def finish_link(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    """Toda saída volta para `/integrar?aba=jira&jira=<ok|cancelado|state|sem_acesso|erro>`."""
    app = request.app
    if not oauth_configured(app):
        raise HTTPException(404, "A conexão com o Jira não está configurada neste hub.")
    s = app.state.settings
    if error:
        return _back(request, "cancelado")
    expected = request.cookies.get(STATE_COOKIE)
    user_id = read_state(s.session_secret, state)
    if not (code and state and expected and hmac.compare_digest(state, expected)) or user_id is None:
        return _back(request, "state")
    http = _http(app)
    try:
        tok = jira_oauth.exchange_code(http, s.jira_client_id, s.jira_client_secret, code, s.jira_redirect_uri)
        cloud = jira_oauth.cloud_id(http, tok["access_token"], s.jira_base_url)
        if cloud is None:
            return _back(request, "sem_acesso")
        me = _user_jira(app, cloud, tok["access_token"]).myself()
        with app.state.pool.connection() as c:
            row = c.execute(
                """INSERT INTO jira_accounts (user_id, account_id, display_name, email, cloud_id, access_token,
                                              refresh_token, expires_at)
                   SELECT id, %s, %s, %s, %s, %s, %s, %s FROM users WHERE id = %s AND is_active
                   ON CONFLICT (user_id) DO UPDATE SET account_id = EXCLUDED.account_id,
                     display_name = EXCLUDED.display_name, email = EXCLUDED.email, cloud_id = EXCLUDED.cloud_id,
                     access_token = EXCLUDED.access_token, refresh_token = EXCLUDED.refresh_token,
                     expires_at = EXCLUDED.expires_at, linked_at = now()
                   RETURNING user_id""",
                (me.get("accountId"), me.get("displayName") or me.get("accountId"), me.get("emailAddress"), cloud,
                 secrets.encrypt(tok["access_token"]), secrets.encrypt(tok["refresh_token"]),
                 datetime.now(timezone.utc) + timedelta(seconds=tok["expires_in"]), user_id)).fetchone()
    except (jira_oauth.OAuthError, JiraError, httpx.HTTPError, secrets.SecretsError) as e:
        log.warning("conectar o Jira falhou: %s: %s", type(e).__name__, e)
        return _back(request, "erro")
    if row is None:
        return _back(request, "erro")
    log.info("jira conectado: usuário %s → %s", user_id, me.get("displayName"))
    return _back(request, "ok")


@me_router.delete("/me/jira", status_code=204)
def unlink(request: Request, user=Depends(current_user)):
    _no_impersonation(user)
    with own_connection(request.app.state.settings.database_url) as c:
        c.execute("DELETE FROM jira_accounts WHERE user_id = %s", (user["id"],))
    cache = getattr(request.app.state, "jira_cache", None) or {}
    for k in [k for k in cache if k[0] == user["id"]]:
        cache.pop(k, None)
    return Response(status_code=204)
