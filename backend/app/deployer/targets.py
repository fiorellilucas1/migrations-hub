"""Conexão de um banco de destino a partir do `connection_ref` (o nome do secret).

No protótipo o "secret" são variáveis de ambiente do deployer: `secret/clientea-dev` vira
HUB_TARGET_CLIENTEA_DEV_HOST, _PORT (padrão 5432), _DATABASE, _USER e _PASSWORD.
Para usar um cofre de segredos depois, só esta função muda. O banco do hub guarda só o nome.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


class SecretError(Exception):
    """O secret do banco não existe ou está incompleto. A mensagem cita só nomes de variáveis, nunca valores."""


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
    return Target(host=os.environ[prefix + "HOST"], port=int(os.environ.get(prefix + "PORT", "5432")),
                  database=os.environ[prefix + "DATABASE"], user=os.environ[prefix + "USER"],
                  password=os.environ[prefix + "PASSWORD"])
