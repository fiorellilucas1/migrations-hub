"""Versões agrupadas pela demanda do Jira (docs/plano-versao-jira.md).

Uma versão (`releases`) junta as requisições mergeadas de uma demanda num escopo. Ela fica aberta até alguém fechar.
No fechamento, ganha o número (major.minor) e cada requisição dela ganha o `version_number`: a ordem de aplicação no
`changelog.yaml`. Enquanto a versão está aberta, o `version_number` fica nulo, e o changelog, o deploy e o modelo do
runner não enxergam a requisição.

- merge com versão aberta da demanda e escopo: entra nela;
- merge depois de fechada: vira patch (major.minor.patch), fechado na hora;
- merge sem demanda: versão própria, fechada na hora (o comportamento de antes).
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from .versions import changelog_yaml

MAJOR = 1

RELEASE_COLUMNS = """r.id, r.scope, r.jira_key, r.jira_summary, r.status, r.major, r.minor, r.patch, r.parent_id,
                     r.created_at, r.closed_at, r.closed_by"""


def label(rel: dict[str, Any]) -> str | None:
    """1.41 ou 1.41.2; None enquanto a versão está aberta."""
    if rel.get("minor") is None:
        return None
    return f"{rel['major']}.{rel['minor']}" + (f".{rel['patch']}" if rel["patch"] else "")


def for_merge(conn: Connection, *, scope: str, jira_key: str | None, jira_summary: str | None) -> tuple[dict[str, Any], bool]:
    """A versão em que a requisição entra no merge e se ela fecha na hora (patch ou sem demanda). Cria a versão quando
    precisa. Chamar com o lock do merge."""
    if jira_key is None:
        return _insert(conn, scope=scope, jira_key=None, jira_summary=None), True
    open_ = conn.execute(f"SELECT {RELEASE_COLUMNS} FROM releases r WHERE r.jira_key = %s AND r.scope = %s "
                         "AND r.status <> 'closed'", (jira_key, scope)).fetchone()
    if open_ is not None:
        if open_["status"] == "closing":
            raise ReleaseBusy(f"A versão de {jira_key} ({scope}) está fechando. Tente de novo em instantes.")
        return open_, False
    base = conn.execute(f"SELECT {RELEASE_COLUMNS} FROM releases r WHERE r.jira_key = %s AND r.scope = %s "
                        "AND r.patch = 0 ORDER BY r.minor DESC LIMIT 1", (jira_key, scope)).fetchone()
    if base is not None:
        return _insert(conn, scope=scope, jira_key=jira_key, jira_summary=jira_summary, parent=base), True
    return _insert(conn, scope=scope, jira_key=jira_key, jira_summary=jira_summary), False


class ReleaseBusy(Exception):
    pass


def _insert(conn: Connection, *, scope: str, jira_key: str | None, jira_summary: str | None,
            parent: dict[str, Any] | None = None) -> dict[str, Any]:
    patch = 0
    if parent is not None:
        patch = conn.execute("SELECT coalesce(max(patch), 0) + 1 AS p FROM releases WHERE parent_id = %s",
                             (parent["id"],)).fetchone()["p"]
    return conn.execute(
        f"""INSERT INTO releases (scope, jira_key, jira_summary, patch, parent_id) VALUES (%s, %s, %s, %s, %s)
            RETURNING {RELEASE_COLUMNS.replace('r.', '')}""",
        (scope, jira_key, jira_summary, patch, parent["id"] if parent else None)).fetchone()


def number(conn: Connection, rel: dict[str, Any], *, closed_by: int) -> dict[str, Any]:
    """Fecha a versão no banco do hub: o número dela e um `version_number` para cada requisição mergeada que ainda não
    tem, na ordem do merge. Não mexe no Git: quem chama grava o `changelog.yaml` na mesma transação."""
    if rel["parent_id"] is not None:
        parent = conn.execute("SELECT major, minor FROM releases WHERE id = %s", (rel["parent_id"],)).fetchone()
        major, minor = parent["major"], parent["minor"]
    else:
        major = MAJOR
        minor = conn.execute("SELECT coalesce(max(minor), 0) + 1 AS m FROM releases WHERE major = %s AND patch = 0",
                             (major,)).fetchone()["m"]
    migs = conn.execute("SELECT id FROM migrations WHERE release_id = %s AND merged_at IS NOT NULL "
                        "AND version_number IS NULL ORDER BY merged_at, id", (rel["id"],)).fetchall()
    for m in migs:
        conn.execute("UPDATE migrations SET version_number = nextval('migration_version_seq') WHERE id = %s", (m["id"],))
    return conn.execute(
        f"""UPDATE releases SET status = 'closed', major = %s, minor = %s, closed_at = now(), closed_by = %s
            WHERE id = %s RETURNING {RELEASE_COLUMNS.replace('r.', '')}""",
        (major, minor, closed_by, rel["id"])).fetchone()


def changelog_content(conn: Connection, extra: list[tuple[int, int, str]] = ()) -> str:
    """O `changelog.yaml` da `main`: só as requisições de versões fechadas (com `version_number`), mais `extra`
    ((version_number, request_id, file_path)) que ainda vai ser gravada."""
    rows = conn.execute("SELECT version_number, request_id, file_path FROM migrations "
                        "WHERE version_number IS NOT NULL").fetchall()
    return changelog_yaml([(r["version_number"], r["request_id"], r["file_path"]) for r in rows] + list(extra))
