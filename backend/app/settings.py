"""Configuração por variáveis de ambiente. Valores nunca ficam no código."""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    session_secret: str
    auth_mode: str  # "dev": login sem GitHub, com o usuário de HUB_DEV_USER_GITHUB_ID; "github": login pelo GitHub
    dev_user_github_id: int | None
    cookie_secure: bool
    front_url: str
    session_hours: int = 8
    # Login pelo GitHub (só em auth_mode="github"): o GitHub App e a org exigida.
    github_client_id: str = ""
    github_client_secret: str = ""
    github_org: str = ""
    github_redirect_uri: str = ""
    # Reconferência da org durante a sessão, com a credencial do próprio GitHub App (ver app/org_check.py).
    github_app_id: str = ""
    github_app_private_key: str = ""
    org_recheck_minutes: int = 5
    # Endereço público do hub (ex.: https://hub-migrations.ngrok.dev), para os links que o MCP devolve. Vazio: links relativos.
    public_url: str = ""
    # Vincular a conta do Discord (página Integrações): o app do Discord, OAuth2 com escopo identify. Vazio: desligado.
    discord_client_id: str = ""
    discord_client_secret: str = ""
    discord_redirect_uri: str = ""
    # Bot do Discord (o mesmo do hub-notifier) e o servidor onde ele está: a tela Gestão > Alertas lista os canais,
    # cargos e emojis do servidor e o "Enviar teste" manda direto. Vazio: a tela mostra que não está configurado.
    discord_bot_token: str = ""
    discord_guild_id: str = ""
    # Jira da FENG (a demanda de cada requisição). Com o site e o app OAuth (ou a conta de serviço), a demanda é
    # obrigatória. A conta de serviço (e-mail e token) só confere a demanda colada por quem não conectou a conta.
    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    jira_client_id: str = ""  # app OAuth da Atlassian: cada pessoa conecta a própria conta
    jira_client_secret: str = ""
    jira_redirect_uri: str = ""
    # Ambientes locais: a imagem do agente que cada pessoa roda no PC (pasta agent/) e a do Postgres que ele sobe.
    local_agent_image: str = "ghcr.io/fiorellilucas1/hub-agente:latest"
    local_pg_image: str = "postgres:16"


GITHUB_VARS = ("HUB_GITHUB_CLIENT_ID", "HUB_GITHUB_CLIENT_SECRET", "HUB_GITHUB_ORG", "HUB_GITHUB_REDIRECT_URI",
               "HUB_GITHUB_APP_ID", "HUB_GITHUB_APP_PRIVATE_KEY_FILE")


def read_private_key(key_file: str) -> str:
    """A chave privada do GitHub App (HUB_GITHUB_APP_PRIVATE_KEY_FILE)."""
    try:
        with open(key_file, encoding="utf-8") as f:
            private_key = f.read()
    except OSError as e:
        raise RuntimeError(f"HUB_GITHUB_APP_PRIVATE_KEY_FILE: não deu para ler {key_file} ({e.strerror})") from e
    if "PRIVATE KEY" not in private_key:
        raise RuntimeError(f"HUB_GITHUB_APP_PRIVATE_KEY_FILE: {key_file} não é uma chave privada (.pem) do GitHub App")
    return private_key


def load_settings() -> Settings:
    secret = os.environ.get("HUB_SESSION_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError("HUB_SESSION_SECRET precisa ter pelo menos 32 caracteres")
    auth_mode = os.environ.get("HUB_AUTH_MODE", "github")
    if auth_mode not in ("dev", "github"):
        raise RuntimeError("HUB_AUTH_MODE precisa ser 'dev' ou 'github'")
    if auth_mode == "github":
        missing = [k for k in GITHUB_VARS if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"HUB_AUTH_MODE=github precisa de {', '.join(missing)}")
    private_key = ""
    if auth_mode == "github":
        private_key = read_private_key(os.environ["HUB_GITHUB_APP_PRIVATE_KEY_FILE"])
    dev_user = os.environ.get("HUB_DEV_USER_GITHUB_ID")
    return Settings(
        database_url=os.environ["HUB_DATABASE_URL"],
        session_secret=secret,
        auth_mode=auth_mode,
        dev_user_github_id=int(dev_user) if dev_user else None,
        cookie_secure=os.environ.get("HUB_COOKIE_SECURE", "true").lower() != "false",
        front_url=os.environ.get("HUB_FRONT_URL", "/"),
        github_client_id=os.environ.get("HUB_GITHUB_CLIENT_ID", ""),
        github_client_secret=os.environ.get("HUB_GITHUB_CLIENT_SECRET", ""),
        github_org=os.environ.get("HUB_GITHUB_ORG", ""),
        github_redirect_uri=os.environ.get("HUB_GITHUB_REDIRECT_URI", ""),
        github_app_id=os.environ.get("HUB_GITHUB_APP_ID", ""),
        github_app_private_key=private_key,
        org_recheck_minutes=int(os.environ.get("HUB_GITHUB_ORG_RECHECK_MINUTES", "5")),
        public_url=os.environ.get("HUB_PUBLIC_URL", "").rstrip("/"),
        discord_client_id=os.environ.get("HUB_DISCORD_CLIENT_ID", ""),
        discord_client_secret=os.environ.get("HUB_DISCORD_CLIENT_SECRET", ""),
        discord_redirect_uri=os.environ.get("HUB_DISCORD_REDIRECT_URI", ""),
        discord_bot_token=os.environ.get("HUB_DISCORD_BOT_TOKEN", ""),
        discord_guild_id=os.environ.get("HUB_DISCORD_GUILD_ID", "").strip(),
        jira_base_url=os.environ.get("HUB_JIRA_BASE_URL", "").strip().rstrip("/"),
        jira_email=os.environ.get("HUB_JIRA_EMAIL", "").strip(),
        jira_api_token=os.environ.get("HUB_JIRA_API_TOKEN", "").strip(),
        jira_client_id=os.environ.get("HUB_JIRA_CLIENT_ID", "").strip(),
        jira_client_secret=os.environ.get("HUB_JIRA_CLIENT_SECRET", "").strip(),
        jira_redirect_uri=os.environ.get("HUB_JIRA_REDIRECT_URI", "").strip(),
        local_agent_image=os.environ.get("HUB_LOCAL_AGENT_IMAGE", "").strip() or "ghcr.io/fiorellilucas1/hub-agente:latest",
        local_pg_image=os.environ.get("HUB_LOCAL_PG_IMAGE", "").strip() or "postgres:16",
    )
