"""Baseline = versão 0 de cada escopo.

O schema do banco de referência (dump só de schema, em SQL puro) fica no repositório de changelogs, na `main`, em
`baselines/whitelabel.sql` e `baselines/client-<nome>.sql`. Registrar ou trocar = um commit na `main` e uma linha em
`hub.baselines` (vale a mais recente do escopo). A baseline nunca é aplicada nos bancos de destino: é só o ponto de
partida dos bancos de teste (checks) e do estado do schema por escopo. Cliente sem baseline própria usa a `whitelabel`.

Registrar pelo terminal (dentro do container da API, sem passar pela tela):
    python -m app.baselines <escopo> <arquivo.sql>      (ou scripts/set-baseline.sh)
"""
from __future__ import annotations

import hashlib
import logging
import re
import os
import sys
from typing import Any

from psycopg import Connection

from .generation import SCOPE, scope_label
from .git import GitProvider

log = logging.getLogger("hub.baselines")

BOT = ("hub[bot]", "hub-bot@hub.local")


class BaselineError(ValueError):
    """Arquivo ou escopo inválido."""


def file_path(scope: str) -> str:
    return f"baselines/{scope_label(scope)}.sql"


# Linhas que o pg_dump/pg_restore recentes põem com uma chave aleatória a cada execução (proteção do psql contra
# meta-comandos no dump). Fora delas, o mesmo dump dá o mesmo arquivo: mesmo sha256 e nenhum commit novo.
_VOLATILE = re.compile(r"^\\(un)?restrict\s.*$\n?", re.M)


def normalize(content: str) -> str:
    return _VOLATILE.sub("", content)


def validate(scope: str, content: str) -> None:
    if not SCOPE.match(scope):
        raise BaselineError(f"escopo '{scope}' inválido; use whitelabel ou client:<nome>")
    if content.startswith("PGDMP"):
        raise BaselineError("o arquivo está no formato custom do pg_dump; converta para SQL puro: "
                            "pg_restore --schema-only --no-owner --no-privileges -f baseline.sql baseline.dump")
    if not content.strip():
        raise BaselineError("o arquivo está vazio")


def register(conn: Connection, provider: GitProvider, *, scope: str, content: str,
             user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Grava a baseline na `main` do repositório de changelogs e registra o commit. Conteúdo igual ao atual não
    cria commit novo (o registro aponta para o mesmo commit). O estado do schema do escopo (e, para a `whitelabel`,
    o de todos os escopos) fica desatualizado e o runner refaz."""
    validate(scope, content)
    content = normalize(content)
    if user:
        from .worker import author_email
        author = (user.get("name") or user["github_login"], author_email(user["github_id"], user["github_login"]))
    else:
        author = BOT
    sha = provider.commit_main(file_path=file_path(scope), content=content, message=f"baseline: {scope}",
                               author_name=author[0], author_email=author[1])
    row = conn.execute(
        """INSERT INTO baselines (scope, file_path, commit_sha, sha256, size_bytes, created_by)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (scope, file_path(scope), sha, hashlib.sha256(content.encode()).hexdigest(), len(content.encode()),
         user["id"] if user else None)).fetchone()
    conn.execute("UPDATE scope_schema SET main_version = -1 WHERE scope = %s OR %s = 'whitelabel'", (scope, scope))
    return get(conn, row["id"])


SELECT = """SELECT b.id, b.scope, b.file_path, b.commit_sha, b.sha256, b.size_bytes, b.created_at,
                   u.github_login AS created_by
            FROM baselines b LEFT JOIN users u ON u.id = b.created_by"""


def get(conn: Connection, baseline_id: int) -> dict[str, Any]:
    return conn.execute(f"{SELECT} WHERE b.id = %s", (baseline_id,)).fetchone()


def current(conn: Connection, scope: str) -> dict[str, Any] | None:
    """A baseline que vale para o escopo: a mais recente dele ou, se não tem, a mais recente da `whitelabel`."""
    return conn.execute(
        f"""{SELECT} WHERE b.scope IN (%s, 'whitelabel')
            ORDER BY b.scope = 'whitelabel', b.id DESC LIMIT 1""", (scope,)).fetchone()


def history(conn: Connection, limit: int = 100) -> list[dict[str, Any]]:
    return conn.execute(f"{SELECT} ORDER BY b.id DESC LIMIT %s", (limit,)).fetchall()


def main() -> None:
    import psycopg
    from psycopg.rows import dict_row

    from .git import make_provider

    if len(sys.argv) != 3:
        sys.exit("uso: python -m app.baselines <escopo> <arquivo.sql | ->")
    scope, path = sys.argv[1], sys.argv[2]
    content = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], row_factory=dict_row,
                         options="-c search_path=hub") as conn:
        try:
            row = register(conn, make_provider(), scope=scope, content=content)
        except BaselineError as e:
            sys.exit(f"recusada: {e}")
    print(f"baseline de {row['scope']} registrada: {row['file_path']} no commit {row['commit_sha'][:12]} "
          f"({row['size_bytes']} bytes, sha256 {row['sha256'][:12]})")


if __name__ == "__main__":
    main()
