"""Publisher do hub: publica no Git as requisições em `awaiting_publish`.

Para cada requisição (fila com FOR UPDATE SKIP LOCKED, a mais antiga sem tentativa recente primeiro):
gera o arquivo de novo, faz branch, commit e PR, grava a linha em `migrations` com o SHA real,
cria um `check_run` em `queued` e passa a requisição para `awaiting_checks`. Tudo numa transação.

Se o Git falhar, a transação é desfeita, a requisição continua em `awaiting_publish` com o erro em
`publish_error` e espera antes da próxima tentativa: 30 s depois da primeira falha seguida, e o dobro a cada nova
falha, até 10 min (`publish_failures`, `publish_retry_at`). Enquanto espera, fica fora da fila e as outras seguem;
com o GitHub fora, o publisher não fica num laço apertado.
Publicar de novo o mesmo conteúdo não cria commit novo, então repetir uma tentativa não duplica nada.

    python -m app.publisher
"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from . import alerts, checks, heartbeat
from .db import CONN_OPTIONS
from .generation import GenerationError, generate, slugify
from .git import GitError, GitProvider, make_provider

log = logging.getLogger("hub.publisher")

RETRY_BASE_SECONDS = 30      # espera depois da primeira falha seguida
RETRY_MAX_SECONDS = 600      # teto da espera


def retry_delay(failures: int) -> int:
    """Segundos de espera depois da `failures`-ésima falha seguida (1, 2, 3...): 30, 60, 120... até 600."""
    return min(RETRY_BASE_SECONDS * 2 ** min(max(failures - 1, 0), 10), RETRY_MAX_SECONDS)


PICK = """
    SELECT r.id, r.title, r.mode, r.scope, r.input, r.branch, r.schema_facts,
           u.github_id, u.github_login, u.name
    FROM requests r JOIN users u ON u.id = r.requester_id
    WHERE r.status = 'awaiting_publish' {only}
      AND (r.publish_retry_at IS NULL OR r.publish_retry_at <= now())
    ORDER BY r.updated_at, r.id
    LIMIT 1
    FOR UPDATE OF r SKIP LOCKED
"""


def author_email(github_id: int, login: str) -> str:
    """E-mail privado oficial do GitHub: o commit aparece com o avatar da pessoa."""
    return f"{github_id}+{login}@users.noreply.github.com"


def _publish(conn: Connection, provider: GitProvider, row: dict) -> None:
    heartbeat.doing("publish", request_id=row["id"], step="arquivo")
    f = generate(request_id=row["id"], title=row["title"], mode=row["mode"], scope=row["scope"],
                 input=row["input"], author=row["github_login"], facts=row["schema_facts"])
    branch = row["branch"] or f"migration/{row['id']}-{slugify(row['title'])}"
    previous = conn.execute(
        "SELECT file_path FROM migrations WHERE request_id = %s ORDER BY id DESC LIMIT 1", (row["id"],)
    ).fetchone()
    heartbeat.step("git")
    result = provider.publish(
        branch=branch, file_path=f.file_path, content=f.content,
        message=f"migration: {row['title']} (requisição {row['id']})",
        author_name=row["name"] or row["github_login"],
        author_email=author_email(row["github_id"], row["github_login"]),
        previous_path=previous["file_path"] if previous else None,
    )
    mig = conn.execute(
        """INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (request_id, commit_sha) DO NOTHING RETURNING id""",
        (row["id"], f.changeset_id, f.file_path, row["scope"], result.pr_url, result.commit_sha),
    ).fetchone()
    heartbeat.step("check")
    status = "awaiting_checks"
    if mig is not None:
        checks.enqueue(conn, mig["id"], row["scope"])   # um check por banco do escopo
    else:
        # O conteúdo gerado é igual a um commit que já existe (ex.: correção que não mudou nada).
        # Não há commit novo: vale o que esse commit já tem.
        mig = conn.execute("SELECT id FROM migrations WHERE request_id = %s AND commit_sha = %s",
                           (row["id"], result.commit_sha)).fetchone()
        dba = conn.execute("""SELECT decision FROM decisions WHERE migration_id = %s AND origin = 'dba'
                              ORDER BY id DESC LIMIT 1""", (mig["id"],)).fetchone()
        if dba:
            status = dba["decision"]  # approved | rejected
        elif not conn.execute("""SELECT 1 FROM check_runs WHERE migration_id = %s
                                 AND status IN ('queued', 'running')""", (mig["id"],)).fetchone():
            checks.enqueue(conn, mig["id"], row["scope"])
    conn.execute(
        """UPDATE requests SET status = %s, branch = %s, publish_error = NULL, publish_failures = 0,
                  publish_retry_at = NULL, updated_at = now()
           WHERE id = %s""", (status, branch, row["id"]))
    log.info("requisição %s publicada: %s %s", row["id"], branch, result.commit_sha[:12])


def publish_one(conn: Connection, provider: GitProvider, only_request_id: int | None = None) -> bool:
    """Publica a próxima requisição da fila. Devolve False se não há nada para tentar agora (fila vazia, ou só
    requisições esperando depois de uma falha). Uma falha devolve True: o laço segue para a próxima da fila, e a que
    falhou só volta depois da espera.

    `conn` precisa estar em autocommit (cada chamada abre a própria transação).
    `only_request_id` restringe a uma requisição (usado nos testes).
    """
    failure: tuple[int, str] | None = None
    with conn.transaction():
        only = "AND r.id = %s" if only_request_id is not None else ""
        params = (only_request_id,) if only_request_id is not None else ()
        row = conn.execute(PICK.format(only=only), params).fetchone()
        if row is None:
            return False
        try:
            _publish(conn, provider, row)
        except (GitError, GenerationError) as e:
            failure = (row["id"], f"{type(e).__name__}: {e}")
            raise psycopg.Rollback()
    if failure:
        request_id, error = failure
        log.warning("requisição %s não publicada: %s", request_id, error)
        with conn.transaction():
            # Só a primeira falha seguida vira alerta: as novas tentativas não repetem o aviso.
            prev = conn.execute("SELECT publish_error IS NULL AS first, publish_failures FROM requests WHERE id = %s",
                                (request_id,)).fetchone()
            failures = prev["publish_failures"] + 1
            conn.execute("""UPDATE requests SET publish_error = %s, publish_failures = %s,
                                  publish_retry_at = now() + make_interval(secs => %s), updated_at = now()
                           WHERE id = %s""", (error, failures, retry_delay(failures), request_id))
            log.info("requisição %s: falha %s seguida, nova tentativa em %ss", request_id, failures, retry_delay(failures))
            if prev["first"]:
                alerts.emit(conn, "request.publish_failed", request_id=request_id, error=error)
    return True


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    poll = float(os.environ.get("HUB_POLL_SECONDS", "2"))
    provider = make_provider()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options=CONN_OPTIONS) as conn:
        log.info("publisher iniciado (provider %s)", type(provider).__name__)
        heartbeat.start("publisher")
        while True:
            try:
                worked = publish_one(conn, provider)
            except Exception:
                log.exception("erro inesperado no publisher")
                worked = False
            if not worked:
                heartbeat.idle()
                time.sleep(poll)


if __name__ == "__main__":
    main()
