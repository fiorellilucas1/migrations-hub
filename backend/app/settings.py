"""Configuração por variáveis de ambiente. Valores nunca ficam no código."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    session_secret: str
    auth_mode: str  # "dev": login sem GitHub, com o usuário de HUB_DEV_USER_GITHUB_ID
    dev_user_github_id: int | None
    cookie_secure: bool
    front_url: str
    session_hours: int = 8


def load_settings() -> Settings:
    secret = os.environ.get("HUB_SESSION_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("HUB_SESSION_SECRET precisa ter pelo menos 32 caracteres")
    dev_user = os.environ.get("HUB_DEV_USER_GITHUB_ID")
    return Settings(
        database_url=os.environ["HUB_DATABASE_URL"],
        session_secret=secret,
        auth_mode=os.environ.get("HUB_AUTH_MODE", "github"),
        dev_user_github_id=int(dev_user) if dev_user else None,
        cookie_secure=os.environ.get("HUB_COOKIE_SECURE", "true").lower() != "false",
        front_url=os.environ.get("HUB_FRONT_URL", "/"),
    )
