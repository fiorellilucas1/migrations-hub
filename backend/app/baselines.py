"""v0 de cada escopo, fixa.

O gestor cadastra o escopo (`whitelabel` ou um cliente) com a v0 dele: um dump só de schema, em SQL puro
(`pg_dump --schema-only -Fp`). A do cliente vale para os três ambientes (débito técnico: na vida real cada ambiente
difere). A v0 **não muda mais**: registrar de novo é recusado. Fica no repositório de changelogs, na `main`, em
`baselines/<escopo>.sql`, e em `scope.baselines`. Nunca é aplicada no banco: é só o ponto de partida do schema do
escopo e dos checks.

Pelo terminal, para um escopo ainda sem v0 (dentro do container da API):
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


class BaselineFixed(BaselineError):
    """O escopo já tem v0: ela é fixa."""


def file_path(scope: str) -> str:
    return f"baselines/{scope_label(scope)}.sql"


# Linhas que o pg_dump/pg_restore recentes põem com uma chave aleatória a cada execução (proteção do psql contra
# meta-comandos no dump). Fora delas, o mesmo dump dá o mesmo arquivo: mesmo sha256 e nenhum commit novo.
_VOLATILE = re.compile(r"^\\(un)?restrict\s.*$\n?", re.M)


def normalize(content: str) -> str:
    return _VOLATILE.sub("", content)


def validate(scope: str, content: str) -> None:
    if not SCOPE.match(scope):
        raise BaselineError(f"escopo '{scope}' inválido; use whitelabel ou o nome do cliente (ex.: flamengo)")
    if content.startswith("PGDMP"):
        raise BaselineError("o arquivo está no formato custom do pg_dump; converta para SQL puro: "
                            "pg_restore --schema-only --no-owner --no-privileges -f baseline.sql baseline.dump")
    if not content.strip():
        raise BaselineError("o arquivo está vazio")


def register(conn: Connection, provider: GitProvider, *, scope: str, content: str,
             user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Grava a v0 do escopo na `main` do repositório de changelogs e registra o commit. Recusa se o escopo já tem v0
    (ela é fixa). O schema do escopo fica desatualizado e o checker relê."""
    validate(scope, content)
    if current(conn, scope):
        raise BaselineFixed(f"o escopo {scope} já tem v0, e ela é fixa")
    content = normalize(content)
    if user:
        from .publisher import author_email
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
    conn.execute("UPDATE scope_schema SET main_version = -1 WHERE scope = %s", (scope,))
    return get(conn, row["id"])


SELECT = """SELECT b.id, b.scope, b.file_path, b.commit_sha, b.sha256, b.size_bytes, b.created_at,
                   u.github_login AS created_by
            FROM baselines b LEFT JOIN users u ON u.id = b.created_by"""


def get(conn: Connection, baseline_id: int) -> dict[str, Any]:
    return conn.execute(f"{SELECT} WHERE b.id = %s", (baseline_id,)).fetchone()


def current(conn: Connection, scope: str) -> dict[str, Any] | None:
    """A v0 do escopo: a mais recente registrada para ele."""
    return conn.execute(f"{SELECT} WHERE b.scope = %s ORDER BY b.id DESC LIMIT 1", (scope,)).fetchone()


def history(conn: Connection, limit: int = 100) -> list[dict[str, Any]]:
    return conn.execute(f"{SELECT} ORDER BY b.id DESC LIMIT %s", (limit,)).fetchall()


def main() -> None:
    import psycopg
    from psycopg.rows import dict_row

    from .db import CONN_OPTIONS
    from .git import make_provider

    if len(sys.argv) != 3:
        sys.exit("uso: python -m app.baselines <escopo> <arquivo.sql | ->")
    scope, path = sys.argv[1], sys.argv[2]
    content = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], row_factory=dict_row,
                         options=CONN_OPTIONS) as conn:
        try:
            row = register(conn, make_provider(), scope=scope, content=content)
        except BaselineError as e:
            sys.exit(f"recusada: {e}")
        conn.execute("INSERT INTO scopes (name) VALUES (%s) ON CONFLICT DO NOTHING", (scope,))
    print(f"baseline de {row['scope']} registrada: {row['file_path']} no commit {row['commit_sha'][:12]} "
          f"({row['size_bytes']} bytes, sha256 {row['sha256'][:12]})")


if __name__ == "__main__":
    main()
