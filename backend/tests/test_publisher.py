"""Testes do publisher: fila de `awaiting_publish` → branch, commit, PR, migration e check_run."""
import os
import subprocess

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.db import CONN_OPTIONS
from app.git import GitError, GitProvider
from app.git.local import LocalGitProvider
from app.publisher import author_email, publish_one, retry_delay

GUIDED = {"operations": [{"type": "add_column", "table": "iam.member",
                          "column": {"name": "email", "data_type": "varchar(255)"}}]}


@pytest.fixture()
def conn():
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options=CONN_OPTIONS) as c:
        yield c


@pytest.fixture()
def provider(tmp_path):
    return LocalGitProvider(tmp_path / "changelogs.git")


def new_request(conn, title="Adicionar email em member", status="awaiting_publish", inp=GUIDED):
    dev = conn.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    return conn.execute(
        """INSERT INTO requests (requester_id, title, mode, scope, input, status)
           VALUES (%s, %s, 'guided', 'whitelabel', %s, %s) RETURNING id""",
        (dev, title, Jsonb(inp), status)).fetchone()["id"]


def req(conn, rid):
    return conn.execute("SELECT * FROM requests WHERE id = %s", (rid,)).fetchone()


def migrations(conn, rid):
    return conn.execute("SELECT * FROM migrations WHERE request_id = %s ORDER BY id", (rid,)).fetchall()


def git(repo, *args):
    return subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


class FailingProvider(GitProvider):
    def publish(self, **kwargs):
        raise GitError("remoto fora do ar")

    def read_file(self, ref, path):
        raise GitError("remoto fora do ar")

    def merge(self, **kwargs):
        raise GitError("remoto fora do ar")

    def commit_main(self, **kwargs):
        raise GitError("remoto fora do ar")


def test_publica_e_enfileira_o_check(conn, provider):
    rid = new_request(conn)
    assert publish_one(conn, provider, only_request_id=rid) is True
    r = req(conn, rid)
    assert r["status"] == "awaiting_checks"
    assert r["branch"] == f"migration/{rid}-adicionar-email-em-member"
    assert r["publish_error"] is None
    [m] = migrations(conn, rid)
    assert m["commit_sha"] == git(provider.repo, "rev-parse", r["branch"])
    assert m["changeset_id"] == f"r{rid}-adicionar-email-em-member"
    assert m["file_path"] == f"changelogs/whitelabel/r{rid}_adicionar-email-em-member.yaml"
    assert m["pr_url"] == f"local:{r['branch']}"
    assert m["version_number"] is None
    runs = conn.execute("SELECT status FROM check_runs WHERE migration_id = %s", (m["id"],)).fetchall()
    assert runs == [{"status": "queued"}]
    # o autor do commit é a pessoa
    assert git(provider.repo, "log", "-1", "--format=%ae", m["commit_sha"]) == author_email(1001, "dev-ana")
    # nada mais na fila para essa requisição
    assert publish_one(conn, provider, only_request_id=rid) is False


def test_fila_vazia(conn, provider):
    rid = new_request(conn, status="generation_failed")
    assert publish_one(conn, provider, only_request_id=rid) is False


def test_falha_no_git_mantem_awaiting_publish_e_tenta_de_novo(conn, provider):
    rid = new_request(conn)
    assert publish_one(conn, FailingProvider(), only_request_id=rid) is True
    r = req(conn, rid)
    assert r["status"] == "awaiting_publish"
    assert "remoto fora do ar" in r["publish_error"]
    assert r["branch"] is None
    assert migrations(conn, rid) == []
    # na próxima tentativa (passada a espera), com o Git de volta, publica e limpa o erro
    retry_now(conn, rid)
    assert publish_one(conn, provider, only_request_id=rid) is True
    r = req(conn, rid)
    assert (r["status"], r["publish_error"], r["publish_failures"], r["publish_retry_at"]) == \
        ("awaiting_checks", None, 0, None)


def retry_now(conn, rid):
    """Passa a espera depois de uma falha, como se o tempo tivesse corrido."""
    conn.execute("UPDATE requests SET publish_retry_at = now() - interval '1 second' WHERE id = %s", (rid,))


def test_espera_crescente_entre_tentativas():
    assert [retry_delay(n) for n in range(1, 8)] == [30, 60, 120, 240, 480, 600, 600]
    assert retry_delay(1000) == 600


def test_falha_espera_antes_de_tentar_de_novo(conn, provider):
    rid = new_request(conn)
    assert publish_one(conn, FailingProvider(), only_request_id=rid) is True
    r = req(conn, rid)
    assert r["publish_failures"] == 1
    wait = conn.execute("SELECT extract(epoch FROM publish_retry_at - now()) AS s FROM requests WHERE id = %s",
                        (rid,)).fetchone()["s"]
    assert 25 < wait <= 30
    # Dentro da espera, nem com o Git de volta ela é tentada: o laço do publisher dorme em vez de girar.
    assert publish_one(conn, provider, only_request_id=rid) is False
    assert req(conn, rid)["status"] == "awaiting_publish"
    # Falhas seguidas dobram a espera.
    retry_now(conn, rid)
    assert publish_one(conn, FailingProvider(), only_request_id=rid) is True
    r = req(conn, rid)
    assert r["publish_failures"] == 2
    wait = conn.execute("SELECT extract(epoch FROM publish_retry_at - now()) AS s FROM requests WHERE id = %s",
                        (rid,)).fetchone()["s"]
    assert 55 < wait <= 60


def test_requisicao_esperando_nao_trava_as_outras(conn, provider):
    """A que falhou sai da frente da fila; a próxima publica na volta seguinte do laço."""
    # Tira da frente o que outros testes deixaram na fila, para o publish_one sem filtro pegar só estas.
    conn.execute("UPDATE requests SET status = 'rejected' WHERE status = 'awaiting_publish'")
    waiting = new_request(conn, title="Falhou antes")
    assert publish_one(conn, FailingProvider(), only_request_id=waiting) is True
    conn.execute("UPDATE requests SET updated_at = now() - interval '1 hour' WHERE id = %s", (waiting,))  # a mais antiga
    other = new_request(conn, title="Outra da fila")
    assert publish_one(conn, provider) is True
    assert req(conn, other)["status"] == "awaiting_checks"
    assert req(conn, waiting)["status"] == "awaiting_publish"
    assert publish_one(conn, provider) is False   # só sobrou a que espera: nada a fazer agora


def test_repetir_depois_de_push_sem_registro_nao_duplica(conn, provider):
    """Simula: o push deu certo, mas o banco caiu antes do commit da transação."""
    rid = new_request(conn)
    publish_one(conn, provider, only_request_id=rid)
    first = migrations(conn, rid)[0]
    conn.execute("DELETE FROM check_runs WHERE migration_id = %s", (first["id"],))
    conn.execute("DELETE FROM migrations WHERE id = %s", (first["id"],))
    conn.execute("UPDATE requests SET status = 'awaiting_publish' WHERE id = %s", (rid,))
    publish_one(conn, provider, only_request_id=rid)
    [again] = migrations(conn, rid)
    assert again["commit_sha"] == first["commit_sha"]                     # mesmo commit, sem commit novo
    assert git(provider.repo, "rev-list", "--count", req(conn, rid)["branch"]) == "2"  # README + 1


def test_correcao_gera_commit_novo_na_mesma_branch(conn, provider):
    rid = new_request(conn)
    publish_one(conn, provider, only_request_id=rid)
    branch = req(conn, rid)["branch"]
    # correção: título e conteúdo mudam, e a requisição volta para a fila
    novo = {"operations": [{"type": "add_column", "table": "iam.member",
                            "column": {"name": "email", "data_type": "text"}}]}
    conn.execute("UPDATE requests SET title = 'Email como text', input = %s, status = 'awaiting_publish' WHERE id = %s",
                 (Jsonb(novo), rid))
    publish_one(conn, provider, only_request_id=rid)
    r = req(conn, rid)
    assert r["branch"] == branch                                          # a branch não muda
    m1, m2 = migrations(conn, rid)
    assert m2["commit_sha"] != m1["commit_sha"]
    files = git(provider.repo, "ls-tree", "-r", "--name-only", m2["commit_sha"]).splitlines()
    assert m2["file_path"] in files and m1["file_path"] not in files       # o arquivo antigo saiu
    assert conn.execute("SELECT count(*) AS n FROM check_runs WHERE migration_id = %s", (m2["id"],)).fetchone()["n"] == 1


def test_correcao_sem_mudanca_mantem_a_decisao_do_dba(conn, provider):
    """Se a correção gera o mesmo conteúdo, não há commit novo: vale a decisão que o commit já tem."""
    rid = new_request(conn)
    publish_one(conn, provider, only_request_id=rid)
    [m] = migrations(conn, rid)
    dba = conn.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    conn.execute("UPDATE check_runs SET status = 'succeeded' WHERE migration_id = %s", (m["id"],))
    conn.execute("INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')",
                 (m["id"], dba))
    conn.execute("UPDATE requests SET status = 'awaiting_publish' WHERE id = %s", (rid,))
    publish_one(conn, provider, only_request_id=rid)
    assert req(conn, rid)["status"] == "approved"
    assert len(migrations(conn, rid)) == 1


def test_correcao_sem_mudanca_e_sem_decisao_roda_o_check_de_novo(conn, provider):
    rid = new_request(conn)
    publish_one(conn, provider, only_request_id=rid)
    [m] = migrations(conn, rid)
    conn.execute("UPDATE check_runs SET status = 'failed' WHERE migration_id = %s", (m["id"],))
    conn.execute("UPDATE requests SET status = 'awaiting_publish' WHERE id = %s", (rid,))
    publish_one(conn, provider, only_request_id=rid)
    assert req(conn, rid)["status"] == "awaiting_checks"
    runs = conn.execute("SELECT status FROM check_runs WHERE migration_id = %s ORDER BY id", (m["id"],)).fetchall()
    assert [r["status"] for r in runs] == ["failed", "queued"]


def test_commit_novo_invalida_a_aprovacao(conn, provider):
    rid = new_request(conn)
    publish_one(conn, provider, only_request_id=rid)
    [m1] = migrations(conn, rid)
    dba = conn.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    conn.execute("INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')",
                 (m1["id"], dba))
    conn.execute("UPDATE requests SET status = 'awaiting_publish', title = 'Outro título' WHERE id = %s", (rid,))
    publish_one(conn, provider, only_request_id=rid)
    m1, m2 = migrations(conn, rid)
    assert req(conn, rid)["status"] == "awaiting_checks"           # a aprovação era do commit antigo
    assert conn.execute("SELECT count(*) AS n FROM decisions WHERE migration_id = %s", (m2["id"],)).fetchone()["n"] == 0
