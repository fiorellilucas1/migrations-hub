"""Sessão do hub e rotas de login.

A sessão é um cookie `hub_session` assinado com HMAC (`<user_id>.<expira_em>.<assinatura>`).
Nenhum token do GitHub é guardado.

- `HUB_AUTH_MODE=github`: login pelo GitHub. Entra quem é membro ativo da org `HUB_GITHUB_ORG` **e** existe
  ativo em `auth.users` (pelo `github_id`). Não há cadastro pelo login nem usuário e senha.
- `HUB_AUTH_MODE=dev` (local e testes): o login entra direto com o usuário de `?github_id=` ou de
  `HUB_DEV_USER_GITHUB_ID`, sem GitHub.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from psycopg import Connection
from pydantic import BaseModel

from . import github_oauth, org_check
from .db import get_conn

COOKIE = "hub_session"
AS_COOKIE = "hub_as"  # "entrar como" de quem tem can_impersonate (ver current_user)
STATE_COOKIE = "hub_oauth_state"
STATE_MINUTES = 10
CALLBACK_PATH = "/api/v1/auth/github/callback"
router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger("hub.auth")

# Mensagens do 403 de quem tem sessão mas perdeu o acesso: o front mostra o texto na tela de login.
INACTIVE = "Seu acesso ao hub está desativado. Fale com um DBA."
OUT_OF_ORG = "Sua conta do GitHub não é mais membro da organização {org}. Peça acesso a um DBA."
READ_ONLY = "Você tem acesso só de leitura. Para pedir ou corrigir migrations, peça permissão a um DBA ou gestor."
NO_CREATE = "Você não tem permissão para criar ou corrigir requisições (can_create). Peça a um gestor."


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


def make_as(secret: str, target_id: int, real_id: int, hours: int) -> str:
    """Cookie `hub_as`: usar o hub como `target_id`, pedido por `real_id` (quem tem can_impersonate)."""
    payload = f"{target_id}.{real_id}.{int(time.time()) + hours * 3600}"
    return f"{payload}.{_sign(secret, 'as.' + payload)}"


def read_as(secret: str, value: str | None) -> tuple[int, int] | None:
    """(target_id, real_id) se o cookie `hub_as` é válido e não expirou."""
    if not value or value.count(".") != 3:
        return None
    target, real, expires, sig = value.split(".")
    if not hmac.compare_digest(sig, _sign(secret, f"as.{target}.{real}.{expires}")):
        return None
    if not (target.isdigit() and real.isdigit() and expires.isdigit()) or int(expires) < time.time():
        return None
    return int(target), int(real)


USER_COLS = ("id, github_id, github_login, name, role, can_approve, is_active, can_impersonate, can_manage_users, "
             "is_bootstrap, can_create, can_merge, can_deploy_dev, can_deploy_stg, can_deploy_prod, can_self_approve")


def session_user(request: Request, conn: Connection) -> dict[str, Any]:
    """A pessoa de verdade da sessão (cookie hub_session), conferida: ativa e, no modo github, ainda na org."""
    settings = request.app.state.settings
    user_id = read_session(settings.session_secret, request.cookies.get(COOKIE))
    if user_id is None:
        raise HTTPException(401, "Sem sessão ou sessão expirada.")
    user = conn.execute(f"SELECT {USER_COLS} FROM users WHERE id = %s", (user_id,)).fetchone()
    if user is None:
        raise HTTPException(401, "Sem sessão ou sessão expirada.")
    if not user["is_active"]:
        raise HTTPException(403, INACTIVE)
    # O usuário inicial não tem conta no GitHub: não passa pela checagem da org.
    if settings.auth_mode == "github" and not user["is_bootstrap"] and not org_check.still_member(request.app.state, user):
        raise HTTPException(403, OUT_OF_ORG.format(org=settings.github_org))
    return user


def current_user(request: Request, conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    """Quem age na requisição: a pessoa da sessão ou, se ela tem can_impersonate e escolheu, quem ela está simulando.

    Quem é simulado age com as permissões dele (papel e can_approve). O usuário devolvido ganha
    `impersonated_by` (login de quem está por trás, ou None) e `can_impersonate` (da pessoa de verdade).
    """
    real = session_user(request, conn)
    real["impersonated_by"] = None
    as_ = read_as(request.app.state.settings.session_secret, request.cookies.get(AS_COOKIE))
    if not as_ or as_[1] != real["id"] or not real["can_impersonate"] or as_[0] == real["id"]:
        return real
    target = conn.execute(f"SELECT {USER_COLS} FROM users WHERE id = %s", (as_[0],)).fetchone()
    if target is None or not target["is_active"]:
        return real  # quem era simulado sumiu ou foi desativado: volta a ser a própria pessoa
    return {**target, "impersonated_by": real["github_login"], "can_impersonate": True}


def _set_cookie(response: Response, request: Request, value: str) -> None:
    s = request.app.state.settings
    response.set_cookie(COOKIE, value, max_age=s.session_hours * 3600, httponly=True,
                        secure=s.cookie_secure, samesite="strict", path="/")
    # Login novo começa como a própria pessoa: descarta um "entrar como" antigo.
    response.delete_cookie(AS_COOKIE, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")


@router.get("/config")
def auth_config(request: Request):
    """Público: o modo de login, para o front decidir o que mostrar na tela de entrada."""
    s = request.app.state.settings
    return {"mode": s.auth_mode, "org": s.github_org or None}


def _login_error(request: Request, code: str) -> RedirectResponse:
    """Volta para a tela de login com o motivo (`?erro=`), em vez de mostrar um JSON no navegador."""
    s = request.app.state.settings
    response = RedirectResponse(f"{s.front_url.rstrip('/')}/login?erro={code}", status_code=302)
    response.delete_cookie(STATE_COOKIE, path=CALLBACK_PATH, httponly=True, secure=s.cookie_secure, samesite="lax")
    return response


@router.get("/github/login")
def start_login(request: Request, github_id: int | None = None, conn: Connection = Depends(get_conn, scope="function")):
    """Modo github: manda para a autorização do GitHub. Modo dev: entra como `github_id` ou `HUB_DEV_USER_GITHUB_ID`."""
    s = request.app.state.settings
    if s.auth_mode == "github":
        state = secrets.token_urlsafe(32)
        response = RedirectResponse(github_oauth.authorize_url(s.github_client_id, s.github_redirect_uri, state),
                                    status_code=302)
        # Lax, não Strict: o cookie precisa voltar na navegação que vem do GitHub para o callback.
        response.set_cookie(STATE_COOKIE, state, max_age=STATE_MINUTES * 60, httponly=True,
                            secure=s.cookie_secure, samesite="lax", path=CALLBACK_PATH)
        return response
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
def finish_login(request: Request, code: str | None = None, state: str | None = None,
                 conn: Connection = Depends(get_conn, scope="function")):
    """Volta do GitHub: confere o state, a org e o cadastro em auth.users, e grava a sessão.

    Toda recusa volta para `/login?erro=<state|github|fora_da_org|nao_cadastrado|inativo>`.
    """
    s = request.app.state.settings
    if s.auth_mode != "github":
        raise HTTPException(404, "Só existe em HUB_AUTH_MODE=github.")
    expected = request.cookies.get(STATE_COOKIE)
    if not (code and state and expected and hmac.compare_digest(state, expected)):
        return _login_error(request, "state")
    try:
        token = github_oauth.exchange_code(s.github_client_id, s.github_client_secret, code, s.github_redirect_uri)
        gh_user = github_oauth.get_user(token)
        member = github_oauth.is_active_member(token, s.github_org)
    except github_oauth.GitHubError as e:
        log.warning("login pelo GitHub falhou: %s", e)
        return _login_error(request, "github")
    if not member:
        log.warning("login recusado: %s não é membro ativo de %s", gh_user["login"], s.github_org)
        return _login_error(request, "fora_da_org")
    user = conn.execute("SELECT id, github_login, name, is_active FROM users WHERE github_id = %s",
                        (gh_user["id"],)).fetchone()
    if user is None:
        # Primeiro login de quem é da org: entra como leitor (só vê) e pede permissão a um DBA ou gestor.
        user = conn.execute("""INSERT INTO users (github_id, github_login, name, role, cargo)
                               VALUES (%s, %s, %s, 'viewer', 'viewer')
                               RETURNING id, github_login, name, is_active""",
                            (gh_user["id"], gh_user["login"], gh_user["name"])).fetchone()
        log.warning("novo usuário (leitor): %s (github_id %s)", gh_user["login"], gh_user["id"])
    if not user["is_active"]:
        return _login_error(request, "inativo")
    # O login no GitHub pode mudar (o id não muda): mantém o login e o nome em dia.
    name = gh_user["name"] or user["name"]
    if (gh_user["login"], name) != (user["github_login"], user["name"]):
        conn.execute("UPDATE users SET github_login = %s, name = %s WHERE id = %s", (gh_user["login"], name, user["id"]))
    org_check.mark_ok(request.app.state, user["id"])  # acabou de conferir a org: a próxima é depois do intervalo
    response = RedirectResponse(s.front_url, status_code=302)
    response.delete_cookie(STATE_COOKIE, path=CALLBACK_PATH, httponly=True, secure=s.cookie_secure, samesite="lax")
    _set_cookie(response, request, make_session(s.session_secret, user["id"], s.session_hours))
    log.info("login: %s", gh_user["login"])
    return response


@router.post("/logout", status_code=204)
def logout(request: Request, user: dict = Depends(current_user)):
    response = Response(status_code=204)
    s = request.app.state.settings
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")
    response.delete_cookie(AS_COOKIE, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")
    return response


def require_writer(user: dict = Depends(current_user)) -> dict[str, Any]:
    """Criar ou corrigir requisição pede `can_create`. Leitor (viewer) nunca tem: só vê."""
    if user["role"] == "viewer":
        raise HTTPException(403, READ_ONLY)
    if not user["can_create"]:
        raise HTTPException(403, NO_CREATE)
    return user


def require_manager(user: dict = Depends(current_user)) -> dict[str, Any]:
    """Tela Gestão: só gestor (`can_manage_users`) vê e muda as permissões dos outros."""
    if not user["can_manage_users"]:
        raise HTTPException(403, "Só gestor (can_manage_users) vê e muda as permissões dos usuários.")
    return user


def require_deploy(user: dict, environment: str) -> None:
    """Deploy e rollback pedem a permissão do ambiente do banco (`can_deploy_dev`, `_stg` ou `_prod`)."""
    if not user.get(f"can_deploy_{environment}"):
        raise HTTPException(403, f"Você não tem permissão de deploy em {environment} (can_deploy_{environment}).")


@router.get("/bootstrap")
def bootstrap_login(request: Request, conn: Connection = Depends(get_conn, scope="function")):
    """Entra como o usuário inicial (`hub-inicial`, todas as permissões), sem GitHub e sem senha.

    Só funciona enquanto ele existir e estiver ativo em auth.users: excluir o usuário fecha este caminho. Sem
    segredo: enquanto ele existir, quem conhece o caminho entra como ele. Configure o pessoal e exclua.
    """
    s = request.app.state.settings
    row = conn.execute("SELECT id FROM users WHERE is_bootstrap AND is_active").fetchone()
    if row is None:
        return _login_error(request, "inicial")
    response = RedirectResponse(s.front_url, status_code=302)
    _set_cookie(response, request, make_session(s.session_secret, row["id"], s.session_hours))
    client = request.headers.get("x-forwarded-for") or (request.client.host if request.client else "?")
    log.warning("login do usuário inicial (hub-inicial) por GET /auth/bootstrap, de %s", client)
    return response


# --- "Entrar como": só para quem tem can_impersonate (a pessoa de verdade, não a simulada) ---

def impersonator(request: Request, conn: Connection = Depends(get_conn, scope="function")) -> dict[str, Any]:
    real = session_user(request, conn)
    if not real["can_impersonate"]:
        raise HTTPException(403, "Sem permissão para usar o hub como outra pessoa (can_impersonate).")
    return real


@router.get("/impersonate/users")
def impersonate_users(real: dict = Depends(impersonator), conn: Connection = Depends(get_conn, scope="function")):
    """Os usuários ativos, para o seletor do topo."""
    rows = conn.execute("""SELECT github_id, github_login, name, role, can_approve FROM users
                           WHERE is_active ORDER BY github_login""").fetchall()
    return {"items": rows}


class ImpersonateBody(BaseModel):
    github_id: int


@router.post("/impersonate", status_code=204)
def impersonate(body: ImpersonateBody, request: Request, real: dict = Depends(impersonator),
                conn: Connection = Depends(get_conn, scope="function")):
    """Passa a usar o hub como `github_id`, com as permissões dele. O próprio github_id volta a ser você."""
    s = request.app.state.settings
    target = conn.execute("SELECT id, github_login, is_active FROM users WHERE github_id = %s",
                          (body.github_id,)).fetchone()
    if target is None or not target["is_active"]:
        raise HTTPException(404, "Usuário não encontrado ou inativo.")
    response = Response(status_code=204)
    if target["id"] == real["id"]:
        response.delete_cookie(AS_COOKIE, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")
        log.warning("entrar como: %s voltou a ser ele mesmo", real["github_login"])
        return response
    response.set_cookie(AS_COOKIE, make_as(s.session_secret, target["id"], real["id"], s.session_hours),
                        max_age=s.session_hours * 3600, httponly=True, secure=s.cookie_secure, samesite="strict", path="/")
    log.warning("entrar como: %s agora está como %s", real["github_login"], target["github_login"])
    return response


@router.post("/impersonate/stop", status_code=204)
def stop_impersonating(request: Request, user: dict = Depends(current_user)):
    """Volta a ser a própria pessoa."""
    s = request.app.state.settings
    response = Response(status_code=204)
    response.delete_cookie(AS_COOKIE, path="/", httponly=True, secure=s.cookie_secure, samesite="strict")
    if user["impersonated_by"]:
        log.warning("entrar como: %s voltou a ser ele mesmo", user["impersonated_by"])
    return response
