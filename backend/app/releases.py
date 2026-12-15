"""Versões agrupadas pela demanda do Jira (docs/plano-versao-jira.md). O modelo é o do Git:

- a `main` é o que já foi fechado; cada banco recebe pelo deploy e pode estar numa versão anterior;
- a versão aberta (`releases`, uma por demanda e escopo) é a branch; aprovar uma requisição a põe nela (`enter`);
- fechar é o merge na `main`: a versão ganha o número (major.minor) e cada requisição dela ganha o `version_number`, a
  ordem de aplicação no `changelog.yaml`. Com a versão aberta, o `version_number` fica nulo, e o changelog, o deploy e
  o modelo do runner não enxergam a requisição.

Aprovar depois de fechada abre um patch (major.minor.patch), que também espera alguém fechar. Sem demanda, a requisição
vira versão própria, fechada na hora.

Todo check guarda a base em que rodou (`check_base`: a `main` do escopo e o que já estava na versão aberta). Se a base
mudou, o check está desatualizado: não dá para aprovar, e o hub testa de novo (`recheck`).
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from . import alerts, checks
from .git import GitProvider
from .versions import CHANGELOG_PATH, changelog_yaml

MAJOR = 1

RELEASE_COLUMNS = """r.id, r.scope, r.jira_key, r.jira_summary, r.status, r.major, r.minor, r.patch, r.parent_id,
                     r.created_at, r.closed_at, r.closed_by, r.close_requested_by, r.close_error, r.checked_main"""

# Requisições que ainda podem entrar na versão da demanda. Reprovada ou com falha na geração espera correção.
PENDING = ("awaiting_publish", "awaiting_checks", "checking", "awaiting_dba", "approved")


def label(rel: dict[str, Any]) -> str | None:
    """1.41 ou 1.41.2; None enquanto a versão está aberta."""
    if rel.get("minor") is None:
        return None
    return f"{rel['major']}.{rel['minor']}" + (f".{rel['patch']}" if rel["patch"] else "")


def for_merge(conn: Connection, *, scope: str, jira_key: str | None, jira_summary: str | None) -> tuple[dict[str, Any], bool]:
    """A versão em que a requisição entra ao ser aprovada e se ela fecha na hora (sem demanda). Cria a versão quando
    precisa. Chamar com o lock (`lock`)."""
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
        return _insert(conn, scope=scope, jira_key=jira_key, jira_summary=jira_summary, parent=base), False
    return _insert(conn, scope=scope, jira_key=jira_key, jira_summary=jira_summary), False


class ReleaseBusy(Exception):
    pass


def lock(conn: Connection) -> None:
    """Uma entrada em versão (ou fechamento) de cada vez: a ordem das versões e o `changelog.yaml` dependem disso."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub-merge'))")


# --- a base do check -------------------------------------------------------

def main_of(conn: Connection, scope: str) -> int:
    """O maior `version_number` da `main` que vale para o escopo (as do whitelabel valem para todos)."""
    return conn.execute("SELECT coalesce(max(version_number), 0) AS v FROM migrations WHERE scope IN ('whitelabel', %s)",
                        (scope,)).fetchone()["v"]


def check_base(conn: Connection, request_id: int) -> dict[str, Any]:
    """Sobre o que o check da requisição roda agora: a `main` do escopo e as migrations que já estão na versão aberta
    da demanda dela, em ordem."""
    r = conn.execute("SELECT scope, jira_issue_key FROM requests WHERE id = %s", (request_id,)).fetchone()
    open_ = conn.execute(
        """SELECT m.id FROM releases rl JOIN migrations m ON m.release_id = rl.id AND m.merged_at IS NOT NULL
            WHERE rl.jira_key = %s AND rl.scope = %s AND rl.status <> 'closed' AND m.request_id <> %s
            ORDER BY m.merged_at, m.id""", (r["jira_issue_key"], r["scope"], request_id)).fetchall()
    return {"main": main_of(conn, r["scope"]), "open": [m["id"] for m in open_]}


def recheck(conn: Connection, *, scope: str, jira_key: str | None = None) -> None:
    """Testa de novo as requisições que a mudança desatualizou: com `jira_key`, as da mesma versão aberta; sem ela, as
    que partem da `main` do escopo (todas, quando é whitelabel). O status não muda enquanto o check roda: a requisição
    só sai da Fila do DBA até terminar, sem avisar de novo. Quem já tem check na fila vai rodar com a base nova."""
    rows = conn.execute(
        """SELECT m.id, m.scope FROM requests r
             JOIN LATERAL (SELECT id, scope FROM migrations WHERE request_id = r.id ORDER BY id DESC LIMIT 1) m ON true
            WHERE r.status IN ('checking', 'awaiting_dba', 'approved')
              AND (%(scope)s = r.scope OR (%(key)s::text IS NULL AND %(scope)s = 'whitelabel'))
              AND (%(key)s::text IS NULL OR r.jira_issue_key = %(key)s)
              AND NOT EXISTS (SELECT 1 FROM check_runs c WHERE c.migration_id = m.id AND c.status = 'queued')
            ORDER BY r.id""", {"scope": scope, "key": jira_key}).fetchall()
    for m in rows:
        checks.enqueue(conn, m["id"], m["scope"])


# --- entrar na versão ------------------------------------------------------

def enter(conn: Connection, git: GitProvider, request: dict[str, Any], migration: dict[str, Any],
          actor_id: int) -> dict[str, Any]:
    """Põe a requisição aprovada na versão da demanda: junta a branch na `main` do Git e marca `merged`. O
    `changelog.yaml` só muda sem demanda, quando a versão fecha na hora. Chamar com o lock; GitError e ReleaseBusy
    sobem para quem chama desfazer a transação."""
    rel, close_now = for_merge(conn, scope=request["scope"], jira_key=request["jira_issue_key"],
                               jira_summary=request["jira_issue_summary"])
    number_, extra = None, []
    if close_now:
        number_ = conn.execute("SELECT nextval('migration_version_seq') AS n").fetchone()["n"]
        extra = [(number_, request["id"], migration["file_path"])]
    sha = git.merge(
        branch=request["branch"],
        message=(f"merge: requisição {request['id']} (versão fechada na aprovação)" if close_now else
                 f"merge: requisição {request['id']} na versão aberta {rel['jira_key']} ({rel['scope']})"),
        changelog_path=CHANGELOG_PATH, changelog_content=changelog_content(conn, extra))
    conn.execute("""UPDATE migrations SET release_id = %s, version_number = %s, merged_at = now(), merge_commit_sha = %s
                    WHERE id = %s""", (rel["id"], number_, sha, migration["id"]))
    if close_now:
        rel = number(conn, rel, closed_by=actor_id)
    conn.execute("UPDATE requests SET status = 'merged', updated_at = now() WHERE id = %s", (request["id"],))
    alerts.emit(conn, "request.merged", request_id=request["id"], actor_id=actor_id, version=number_,
                release=label(rel), release_id=rel["id"])
    recheck(conn, scope=rel["scope"], jira_key=None if close_now else rel["jira_key"])
    return rel


def remove(conn: Connection, rel: dict[str, Any], request_id: int, *, actor_id: int, reason: str) -> bool:
    """Tira a requisição da versão aberta: ela fica reprovada com o motivo, e quem pediu pode corrigir. Devolve False se
    ela não está na versão. O arquivo continua na `main` do Git, mas nada o usa: o `changelog.yaml` só inclui versão
    fechada, e a correção é um commit novo na mesma branch. A versão que fica vazia é apagada. Chamar com o lock."""
    m = conn.execute("""UPDATE migrations SET release_id = NULL, merged_at = NULL, merge_commit_sha = NULL
                        WHERE release_id = %s AND request_id = %s AND version_number IS NULL RETURNING id""",
                     (rel["id"], request_id)).fetchone()
    if m is None:
        return False
    conn.execute("INSERT INTO decisions (migration_id, decision, origin, user_id, reason) "
                 "VALUES (%s, 'rejected', 'dba', %s, %s)", (m["id"], actor_id, reason))
    conn.execute("UPDATE requests SET status = 'rejected', updated_at = now() WHERE id = %s", (request_id,))
    alerts.emit(conn, "request.rejected_dba", request_id=request_id, actor_id=actor_id, reason=reason)
    if members(conn, rel["id"]):
        conn.execute("UPDATE releases SET close_error = NULL WHERE id = %s", (rel["id"],))
    else:
        conn.execute("DELETE FROM releases WHERE id = %s", (rel["id"],))
    recheck(conn, scope=rel["scope"], jira_key=rel["jira_key"])
    return True


# --- fechar ----------------------------------------------------------------

def members(conn: Connection, release_id: int) -> list[dict[str, Any]]:
    """As requisições da versão, na ordem em que entraram."""
    return conn.execute("""SELECT id, request_id, file_path, merge_commit_sha FROM migrations
                           WHERE release_id = %s AND merged_at IS NOT NULL ORDER BY merged_at, id""",
                        (release_id,)).fetchall()


def already_tested(conn: Connection, rel: dict[str, Any]) -> bool:
    """O último check da última requisição já rodou com todas as outras da versão sobre a `main` de agora? Então a
    versão inteira está testada, e fechar não precisa de outro teste."""
    *others, last = members(conn, rel["id"])
    run = conn.execute("SELECT status, result FROM check_runs WHERE migration_id = %s ORDER BY id DESC LIMIT 1",
                       (last["id"],)).fetchone()
    return bool(run and run["status"] == "succeeded" and (run["result"] or {}).get("base")
                == {"main": main_of(conn, rel["scope"]), "open": [m["id"] for m in others]})


def finish(conn: Connection, git: GitProvider, rel: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    """Fecha a versão testada: números, `changelog.yaml` na `main` e novo teste de quem partia da `main` antiga.
    Chamar com o lock; GitError sobe para quem chama desfazer a transação."""
    from .worker import author_email   # o worker importa este módulo
    rel = number(conn, rel, closed_by=user["id"])
    git.commit_main(
        file_path=CHANGELOG_PATH, content=changelog_content(conn),
        message=f"versão {label(rel)}: {rel['jira_key']} ({rel['scope']})",
        author_name=user.get("name") or user["github_login"],
        author_email=author_email(user["github_id"], user["github_login"]))
    recheck(conn, scope=rel["scope"])
    return rel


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
        f"""UPDATE releases SET status = 'closed', major = %s, minor = %s, closed_at = now(), closed_by = %s,
                   close_error = NULL
            WHERE id = %s RETURNING {RELEASE_COLUMNS.replace('r.', '')}""",
        (major, minor, closed_by, rel["id"])).fetchone()


def changelog_content(conn: Connection, extra: list[tuple[int, int, str]] = ()) -> str:
    """O `changelog.yaml` da `main`: só as requisições de versões fechadas (com `version_number`), mais `extra`
    ((version_number, request_id, file_path)) que ainda vai ser gravada."""
    rows = conn.execute("SELECT version_number, request_id, file_path FROM migrations "
                        "WHERE version_number IS NOT NULL").fetchall()
    return changelog_yaml([(r["version_number"], r["request_id"], r["file_path"]) for r in rows] + list(extra))
