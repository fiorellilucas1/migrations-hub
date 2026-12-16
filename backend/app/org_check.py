"""Reconferência da org durante a sessão (modo github).

A org é conferida no login com o token da pessoa, que é descartado. Para quem sai da org não continuar
com a sessão até ela expirar (8 h), a API reconfere a filiação a cada `HUB_GITHUB_ORG_RECHECK_MINUTES`
com a credencial do **próprio GitHub App** (instalado na org com "Members: read"), sem guardar token de
ninguém:

    JWT do app (chave privada) → token da instalação na org (1 h, em memória) → GET /orgs/{org}/members/{login}

O resultado fica em memória por usuário. Se o GitHub não responder, a sessão segue e a API tenta de novo
em 1 minuto: queda do GitHub não tira todo mundo do hub. O cache é por processo; a API roda num só.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt

from .github_oauth import API, TIMEOUT, GitHubError

log = logging.getLogger("hub.auth")
RETRY_AFTER_ERROR = 60  # segundos


def app_jwt(app_id: str, private_key: str, now: float | None = None) -> str:
    """JWT do GitHub App (RS256, 9 min). `iat` 60 s no passado por causa de diferença de relógio."""
    now = int(now if now is not None else time.time())
    return jwt.encode({"iat": now - 60, "exp": now + 540, "iss": app_id}, private_key, algorithm="RS256")


def _gh(method: str, path: str, token: str, **kwargs: Any) -> httpx.Response:
    try:
        return httpx.request(method, f"{API}{path}", timeout=TIMEOUT, **kwargs, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"})
    except httpx.HTTPError as e:
        raise GitHubError(f"{method} {path}: {e}") from e


@dataclass
class OrgChecker:
    app_id: str
    private_key: str
    org: str
    recheck_seconds: int
    _token: str | None = None
    _token_until: float = 0.0
    _checked: dict[int, tuple[float, bool]] = field(default_factory=dict)  # user_id -> (próxima checagem, membro?)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _installation_token(self) -> str:
        if self._token and time.time() < self._token_until:
            return self._token
        # Duas requisições ao mesmo tempo podem pedir um token novo cada: inofensivo, o último fica.
        bearer = app_jwt(self.app_id, self.private_key)
        r = _gh("GET", f"/orgs/{self.org}/installation", bearer)
        if r.status_code != 200:
            raise GitHubError(f"GET /orgs/{self.org}/installation: {r.status_code} (o app está instalado na org?)")
        r = _gh("POST", f"/app/installations/{r.json()['id']}/access_tokens", bearer)
        if r.status_code != 201:
            raise GitHubError(f"POST access_tokens: {r.status_code}")
        self._token = r.json()["token"]
        self._token_until = time.time() + 50 * 60  # vale 1 h; renova antes
        return self._token

    def is_member(self, login: str) -> bool:
        """GET /orgs/{org}/members/{login}: 204 é membro; 404 não é (convite pendente também não)."""
        r = _gh("GET", f"/orgs/{self.org}/members/{login}", self._installation_token())
        if r.status_code == 204:
            return True
        if r.status_code == 404:
            return False
        raise GitHubError(f"GET /orgs/{self.org}/members: {r.status_code}")

    def mark_ok(self, user_id: int) -> None:
        """Acabou de ser conferido no login: só reconfere depois do intervalo."""
        with self._lock:
            self._checked[user_id] = (time.time() + self.recheck_seconds, True)

    def still_member(self, user: dict[str, Any]) -> bool:
        now = time.time()
        with self._lock:
            until, ok = self._checked.get(user["id"], (0.0, True))
        if now < until:
            return ok
        # A chamada ao GitHub fica fora do lock: uma checagem lenta não segura as outras requisições.
        try:
            ok, until = self.is_member(user["github_login"]), now + self.recheck_seconds
        except GitHubError as e:
            log.warning("reconferência da org falhou (sessão segue, nova tentativa em 1 min): %s", e)
            until = now + RETRY_AFTER_ERROR
        with self._lock:
            self._checked[user["id"]] = (until, ok)
        if not ok:
            log.warning("sessão encerrada: %s não é mais membro de %s", user["github_login"], self.org)
        return ok


def make_checker(settings) -> OrgChecker | None:
    if settings.auth_mode != "github":
        return None
    return OrgChecker(settings.github_app_id, settings.github_app_private_key, settings.github_org,
                      settings.org_recheck_minutes * 60)


def still_member(state, user: dict[str, Any]) -> bool:
    checker: OrgChecker | None = getattr(state, "org_checker", None)
    return True if checker is None else checker.still_member(user)


def mark_ok(state, user_id: int) -> None:
    checker: OrgChecker | None = getattr(state, "org_checker", None)
    if checker is not None:
        checker.mark_ok(user_id)
