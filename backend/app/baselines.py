"""Baseline = versão 0 de cada banco.

Cada banco de destino é um escopo (`<cliente>:<ambiente>`) e tem a baseline dele: o schema do banco (dump só de schema,
em SQL puro) no repositório de changelogs, na `main`, em `baselines/<cliente>-<ambiente>.sql`. O deployer tira e
registra no cadastro do banco; registrar de novo = um commit na `main` e uma linha em `hub.baselines` (vale a mais
recente). A baseline nunca é aplicada no banco: é só o ponto de partida dos bancos de teste (checks) e do schema do
escopo. O escopo compartilhado (`whitelabel:<ambiente>`) não tem baseline: o check dele usa a de cada banco.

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

from .generation import DB_SCOPE, scope_label, scope_parts, scopes_of, state_key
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
    if not DB_SCOPE.match(scope):
        raise BaselineError(f"escopo '{scope}' inválido: a baseline é de um banco, <cliente>:<ambiente> "
                            "(ex.: flamengo:dev, whitelabel:dev)")
    if content.startswith("PGDMP"):
        raise BaselineError("o arquivo está no formato custom do pg_dump; converta para SQL puro: "
                            "pg_restore --schema-only --no-owner --no-privileges -f baseline.sql baseline.dump")
    if not content.strip():
        raise BaselineError("o arquivo está vazio")


def register(conn: Connection, provider: GitProvider, *, scope: str, content: str,
             user: dict[str, Any] | None = None) -> dict[str, Any]:
    """Grava a baseline do banco na `main` do repositório de changelogs e registra o commit. Conteúdo igual ao atual
    não cria commit novo (o registro aponta para o mesmo commit). O schema do banco e o dos escopos que valem para ele
    (o do cliente, `whitelabel:<ambiente>` e `whitelabel`) ficam desatualizados e o runner refaz."""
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
    invalidate(conn, *scope_parts(scope))
    return get(conn, row["id"])


def invalidate(conn: Connection, client: str, environment: str) -> None:
    """O schema do banco mudou (v0 nova, banco ativado ou desativado): o runner relê ele e os escopos que o contêm."""
    keys = list(dict.fromkeys([state_key(client, environment), *scopes_of(client, environment)]))
    conn.execute("UPDATE scope_schema SET main_version = -1 WHERE scope = ANY(%s)", (keys,))


CAPTURED = """
    SELECT t.id, t.client, t.environment, t.baseline_sql, u.id AS user_id, u.github_id, u.github_login, u.name
    FROM target_databases t LEFT JOIN users u ON u.id = t.created_by
    WHERE t.baseline_status = 'captured' {only}
    ORDER BY t.id LIMIT 1
    FOR UPDATE OF t SKIP LOCKED
"""


def register_captured(conn: Connection, provider: GitProvider, only_target_id: int | None = None) -> bool:
    """Registra a v0 que o deployer tirou de um banco cadastrado (baseline_status captured). Roda no worker, que é
    quem grava no repositório de changelogs. Devolve False se não havia nenhuma. `conn` em autocommit."""
    from .git import GitError
    with conn.transaction():
        only = "AND t.id = %s" if only_target_id is not None else ""
        row = conn.execute(CAPTURED.format(only=only), (only_target_id,) if only else ()).fetchone()
        if row is None:
            return False
        scope = f"{row['client']}:{row['environment']}"
        user = ({"id": row["user_id"], "github_id": row["github_id"], "github_login": row["github_login"],
                 "name": row["name"]} if row["user_id"] else None)
        try:
            b = register(conn, provider, scope=scope, content=row["baseline_sql"], user=user)
        except (BaselineError, GitError) as e:
            conn.execute("""UPDATE target_databases SET baseline_status = 'error', baseline_error = %s,
                            baseline_sql = NULL WHERE id = %s""", (f"{type(e).__name__}: {e}"[:2000], row["id"]))
            log.warning("v0 de %s não registrada: %s", scope, type(e).__name__)
            return True
        conn.execute("""UPDATE target_databases SET baseline_status = 'ok', baseline_at = now(), baseline_sql = NULL
                        WHERE id = %s""", (row["id"],))
        log.info("v0 de %s registrada: %s no commit %s", scope, b["file_path"], b["commit_sha"][:12])
    return True


SELECT = """SELECT b.id, b.scope, b.file_path, b.commit_sha, b.sha256, b.size_bytes, b.created_at,
                   u.github_login AS created_by
            FROM baselines b LEFT JOIN users u ON u.id = b.created_by"""


def get(conn: Connection, baseline_id: int) -> dict[str, Any]:
    return conn.execute(f"{SELECT} WHERE b.id = %s", (baseline_id,)).fetchone()


def current(conn: Connection, scope: str) -> dict[str, Any] | None:
    """A baseline do banco (escopo): a mais recente registrada para ele."""
    return conn.execute(f"{SELECT} WHERE b.scope = %s ORDER BY b.id DESC LIMIT 1", (scope,)).fetchone()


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
