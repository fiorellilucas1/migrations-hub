"""Cifra das credenciais dos bancos de destino (Fernet, da biblioteca cryptography).

A chave vem de HUB_SECRETS_KEY (32 bytes em base64 urlsafe; gere com
`python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"`), fica fora do Git e só a
API (para cifrar no cadastro) e o deployer (para conectar) a têm. Trocar a chave invalida as senhas gravadas: é
preciso cadastrar a senha de novo em cada banco.
"""
from __future__ import annotations

import os

from cryptography.fernet import Fernet, InvalidToken


class SecretsError(Exception):
    """Sem chave, chave inválida ou senha que não decifra com ela. A mensagem nunca traz o segredo."""


def _fernet() -> Fernet:
    key = os.environ.get("HUB_SECRETS_KEY", "").strip()
    if not key:
        raise SecretsError("HUB_SECRETS_KEY não está definida: sem ela o hub não guarda nem usa senha de banco")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise SecretsError("HUB_SECRETS_KEY inválida: precisa ser 32 bytes em base64 urlsafe") from None


def encrypt(plain: str) -> bytes:
    return _fernet().encrypt(plain.encode())


def decrypt(token: bytes) -> str:
    try:
        return _fernet().decrypt(bytes(token)).decode()
    except InvalidToken:
        raise SecretsError("a senha gravada não decifra com a HUB_SECRETS_KEY atual: cadastre a senha de novo") from None
