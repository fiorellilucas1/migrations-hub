"""Versões: uma por requisição aprovada, numerada na linha do escopo dela (WL 43, flamengo 8).

Aprovar é o que cria a versão (`enter`): ela ganha o próximo número da linha, o arquivo entra na `main` do Git e o
`changelog.yaml` passa a incluí-lo. A versão de um banco é o par WL.X: a última whitelabel e a última do cliente
aplicadas nele (função `target_version`).

São dois números: `releases.number` é o que as telas mostram, e só se compara dentro do mesmo escopo;
`migrations.version_number` é único no hub e diz a ordem de aplicação entre as linhas.

Todo check guarda a base em que rodou (`check_base`: a `main` do escopo). Se ela mudou, o check está desatualizado: não
dá para aprovar, e o hub testa de novo (`recheck`).
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from . import alerts, checks
from .generation import SHARED
from .git import GitProvider
from .versions import CHANGELOG_PATH, changelog_yaml

RELEASE_COLUMNS = "r.id, r.scope, r.number, r.created_at, r.created_by"


def label(rel: dict[str, Any]) -> str:
    """WL 43 ou flamengo 8. O mesmo que a função `release_label` do banco."""
    return f"{'WL' if rel['scope'] == SHARED else rel['scope']} {rel['number']}"


def lock(conn: Connection) -> None:
    """Uma aprovação de cada vez: a numeração, a ordem das versões e o `changelog.yaml` dependem disso."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtext('hub-merge'))")


# --- a base do check -------------------------------------------------------

def main_of(conn: Connection, scope: str) -> int:
    """O maior `version_number` da `main` que vale para o escopo (as do whitelabel valem para todos)."""
    return conn.execute("SELECT coalesce(max(version_number), 0) AS v FROM migrations WHERE scope IN ('whitelabel', %s)",
                        (scope,)).fetchone()["v"]


def check_base(conn: Connection, scope: str) -> dict[str, Any]:
    """Sobre o que o check de uma requisição do escopo roda agora."""
    return {"main": main_of(conn, scope)}


def recheck(conn: Connection, *, scope: str) -> None:
    """Testa de novo as requisições que a versão nova do escopo desatualizou: as do mesmo escopo, ou todas, quando é
    whitelabel. O status não muda enquanto o check roda: a requisição só sai da Fila do DBA até terminar, sem avisar
    de novo. Quem já tem check na fila vai rodar com a base nova."""
    rows = conn.execute(
        """SELECT m.id, m.scope FROM requests r
             JOIN LATERAL (SELECT id, scope FROM migrations WHERE request_id = r.id ORDER BY id DESC LIMIT 1) m ON true
            WHERE r.status IN ('checking', 'awaiting_dba', 'approved') AND (%(scope)s = r.scope OR %(scope)s = 'whitelabel')
              AND NOT EXISTS (SELECT 1 FROM check_runs c WHERE c.migration_id = m.id AND c.status = 'queued')
            ORDER BY r.id""", {"scope": scope}).fetchall()
    for m in rows:
        checks.enqueue(conn, m["id"], m["scope"])


# --- aprovar ---------------------------------------------------------------

def enter(conn: Connection, git: GitProvider, request: dict[str, Any], migration: dict[str, Any],
          actor_id: int) -> dict[str, Any]:
    """A requisição aprovada vira a próxima versão da linha do escopo: número, branch e `changelog.yaml` na `main` do
    Git, e status `merged`. Chamar com o lock; GitError sobe para quem chama desfazer a transação."""
    rel = conn.execute(
        f"""INSERT INTO releases AS r (scope, number, created_by)
            SELECT %(scope)s, coalesce(max(number), 0) + 1, %(by)s FROM releases WHERE scope = %(scope)s
            RETURNING {RELEASE_COLUMNS}""", {"scope": request["scope"], "by": actor_id}).fetchone()
    order = conn.execute("SELECT nextval('migration_version_seq') AS n").fetchone()["n"]
    sha = git.merge(branch=request["branch"], message=f"{label(rel)}: requisição {request['id']}",
                    changelog_path=CHANGELOG_PATH,
                    changelog_content=changelog_content(conn, [(order, request["id"], migration["file_path"])]))
    conn.execute("""UPDATE migrations SET release_id = %s, version_number = %s, merged_at = now(), merge_commit_sha = %s
                    WHERE id = %s""", (rel["id"], order, sha, migration["id"]))
    conn.execute("UPDATE requests SET status = 'merged', updated_at = now() WHERE id = %s", (request["id"],))
    alerts.emit(conn, "request.merged", request_id=request["id"], actor_id=actor_id, version=order,
                release=label(rel), release_id=rel["id"])
    recheck(conn, scope=rel["scope"])
    return rel


def changelog_content(conn: Connection, extra: list[tuple[int, int, str]] = ()) -> str:
    """O `changelog.yaml` da `main`: todas as versões, mais `extra` ((version_number, request_id, file_path)), que ainda
    vai ser gravada."""
    rows = conn.execute("SELECT version_number, request_id, file_path FROM migrations "
                        "WHERE version_number IS NOT NULL").fetchall()
    return changelog_yaml([(r["version_number"], r["request_id"], r["file_path"]) for r in rows] + list(extra))
