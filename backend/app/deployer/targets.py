"""Conexão de um banco de destino a partir do `connection_ref` (o nome do secret).

No protótipo o "secret" são variáveis de ambiente do deployer: `secret/clientea-dev` vira
HUB_TARGET_CLIENTEA_DEV_HOST, _PORT (padrão 5432), _DATABASE, _USER e _PASSWORD.
Para usar um cofre de segredos depois, só esta função muda. O banco do hub guarda só o nome.

Trava: o deployer só conecta em `host:porta` listado em HUB_TARGET_ALLOWED (separado por vírgula; porta
padrão 5432). Sem a variável, só o `target-db:5432` do compose. A trava não sabe o que está atrás de uma
porta liberada: um túnel para banco real numa porta da lista passaria.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


class SecretError(Exception):
    """O secret do banco não existe ou está incompleto. A mensagem cita só nomes de variáveis, nunca valores."""


class HostNotAllowed(SecretError):
    """O `host:porta` do secret não está em HUB_TARGET_ALLOWED."""


DEFAULT_ALLOWED = "target-db:5432"


def allowed_hosts() -> set[tuple[str, int]]:
    out = set()
    for item in os.environ.get("HUB_TARGET_ALLOWED", DEFAULT_ALLOWED).split(","):
        item = item.strip()
        if not item:
            continue
        host, _, port = item.partition(":")
        out.add((host.lower(), int(port) if port else 5432))
    return out


@dataclass(frozen=True)
class Target:
    host: str
    port: int
    database: str
    user: str
    password: str = field(repr=False)


def env_prefix(connection_ref: str) -> str:
    name = connection_ref.removeprefix("secret/")
    if not re.fullmatch(r"[a-z0-9_-]+", name):
        raise SecretError(f"connection_ref inválido: {connection_ref!r}")
    return "HUB_TARGET_" + name.upper().replace("-", "_") + "_"


def resolve(connection_ref: str) -> Target:
    prefix = env_prefix(connection_ref)
    missing = [k for k in ("HOST", "DATABASE", "USER", "PASSWORD") if not os.environ.get(prefix + k)]
    if missing:
        raise SecretError(f"secret {connection_ref} incompleto: faltam {', '.join(prefix + k for k in missing)}")
    host, port = os.environ[prefix + "HOST"], int(os.environ.get(prefix + "PORT", "5432"))
    if (host.lower(), port) not in allowed_hosts():
        raise HostNotAllowed(f"o banco de {connection_ref} ({host}:{port}) não está em HUB_TARGET_ALLOWED; "
                             "libere o host:porta no targets.env se ele é mesmo um banco local")
    return Target(host=host, port=port, database=os.environ[prefix + "DATABASE"], user=os.environ[prefix + "USER"],
                  password=os.environ[prefix + "PASSWORD"])
