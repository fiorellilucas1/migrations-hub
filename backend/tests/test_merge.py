"""Merge (Backend 4b): versão, main e changelog.yaml. Precisa do banco do hub (rodar pelo scripts/test.sh)."""
import subprocess

import pytest
from psycopg.types.json import Jsonb

from app.git import GitError, GitProvider
from app.git.local import LocalGitProvider

from tests.test_api import API, GUIDED_OK, client_as, login, user_id
from tests.test_review import client, sql  # noqa: F401 (client é fixture)


def git(repo, *args):
    return subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture()
def provider(client, tmp_path):
    p = LocalGitProvider(tmp_path / "changelogs.git")
    client.app.state.git = p
    yield p
    # Desfaz os merges do teste: os outros testes (runner, worker) leem a "main" pelo banco do hub.
    sql(client, "UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL, release_id = NULL "
                "WHERE merged_at IS NOT NULL OR release_id IS NOT NULL")
    sql(client, "DELETE FROM releases")


def approved(c, provider, title, *, requester=1001, decided=True, scope="whitelabel", jira=None):
    """Requisição aprovada de verdade: branch publicada no Git, check que passou e aprovação do DBA."""
    uid = user_id(c, requester)
    [r] = sql(c, """INSERT INTO requests (requester_id, title, mode, scope, input, status)
                    VALUES (%s, %s, 'guided', %s, %s, 'approved') RETURNING id""", (uid, title, scope, Jsonb(GUIDED_OK)))
    rid = r["id"]
    branch, path = f"migration/{rid}-t", f"changelogs/{scope.replace(':', '-')}/r{rid}_t.yaml"
    pub = provider.publish(branch=branch, file_path=path, content=f"# r{rid}\n", message=f"migration: {title}",
                           author_name="Ana", author_email="1001+dev-ana@users.noreply.github.com")
    sql(c, "UPDATE requests SET branch = %s, jira_issue_key = %s, jira_issue_summary = %s WHERE id = %s",
        (branch, jira, f"demanda {jira}" if jira else None, rid))
    [m] = sql(c, """INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
              (rid, f"r{rid}-t", path, scope, pub.pr_url, pub.commit_sha))
    sql(c, "INSERT INTO check_runs (migration_id, status, result, started_at, finished_at) "
           "VALUES (%s, 'succeeded', %s, now(), now())", (m["id"], Jsonb({"steps": [], "warnings": []})))
    if decided:
        sql(c, "INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')",
            (m["id"], user_id(c, 1002)))
    return rid, m["id"]


def merge(cli, rid):
    return cli.post(f"{API}/requests/{rid}/merge")


def test_merge_da_versao_na_ordem_e_atualiza_o_changelog(client, provider):
    a, _ = approved(client, provider, "A")
    b, _ = approved(client, provider, "B", scope="clientea")
    dba = client_as(client, 1002)

    rb = merge(dba, b)                                     # B entra primeiro
    assert rb.status_code == 200, rb.text
    ra = merge(dba, a)
    assert ra.status_code == 200, ra.text
    vb, va = rb.json()["migrations"][0]["version_number"], ra.json()["migrations"][0]["version_number"]
    assert va == vb + 1 and ra.json()["status"] == "merged"

    main = git(provider.repo, "rev-parse", "main")
    assert ra.json()["migrations"][0]["merge_commit_sha"] == main
    assert git(provider.repo, "log", "-1", "--format=%s", main) == f"merge: requisição {a} (versão fechada no merge)"
    changelog = git(provider.repo, "show", "main:changelogs/changelog.yaml")
    assert changelog.index(f"file: clientea/r{b}_t.yaml") < changelog.index(f"file: whitelabel/r{a}_t.yaml")
    assert f"# ordem {vb} (requisição {b})" in changelog and "relativeToChangelogFile: true" in changelog

    versions = login(client).get(f"{API}/versions").json()["items"]
    assert [v["version_number"] for v in versions[:2]] == [va, vb]
    assert versions[0]["request_id"] == a and versions[0]["title"] == "A" and versions[0]["merge_commit_sha"] == main
    only_client = client.get(f"{API}/versions", params={"scope": "clientea"}).json()["items"]
    assert [v["request_id"] for v in only_client] == [b]


def test_versions_paginacao(client, provider):
    dba = client_as(client, 1002)
    for t in ("A", "B", "C"):
        rid, _ = approved(client, provider, t)
        assert merge(dba, rid).status_code == 200
    first = login(client).get(f"{API}/versions", params={"limit": 2}).json()
    second = client.get(f"{API}/versions", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    numbers = [v["version_number"] for v in first["items"] + second["items"]]
    assert numbers == sorted(numbers, reverse=True) and len(set(numbers)) == 3
    assert client.get(f"{API}/versions", params={"cursor": "x"}).status_code == 400


def test_quem_pode_e_quando(client, provider):
    rid, _ = approved(client, provider, "A")
    assert merge(login(client), rid).status_code == 403                 # dev
    dba = client_as(client, 1002)
    assert merge(dba, 999999999).status_code == 404
    pending, _ = approved(client, provider, "B")
    sql(client, "UPDATE requests SET status = 'awaiting_dba' WHERE id = %s", (pending,))
    assert merge(dba, pending).status_code == 409
    no_dba, _ = approved(client, provider, "C", decided=False)            # status approved sem decisão (não deveria existir)
    assert merge(dba, no_dba).status_code == 409
    assert merge(dba, rid).status_code == 200
    assert merge(dba, rid).status_code == 409                           # já mergeada


class FailingMerge(GitProvider):
    def publish(self, **kwargs):
        raise GitError("x")

    def read_file(self, ref, path):
        raise GitError("x")

    def merge(self, **kwargs):
        raise GitError("remoto fora do ar")

    def commit_main(self, **kwargs):
        raise GitError("remoto fora do ar")


def test_falha_no_git_nao_grava_nada(client, provider):
    rid, mig = approved(client, provider, "A")
    client.app.state.git = FailingMerge()
    r = merge(client_as(client, 1002), rid)
    assert r.status_code == 502 and "nada foi gravado" in r.json()["detail"]
    [row] = sql(client, "SELECT status FROM requests WHERE id = %s", (rid,))
    [m] = sql(client, "SELECT version_number FROM migrations WHERE id = %s", (mig,))
    assert row["status"] == "approved" and m["version_number"] is None


def test_check_desatualizado_depois_de_um_merge(client, provider):
    rid, mig = approved(client, provider, "A")
    other, other_mig = approved(client, provider, "B")
    sql(client, "UPDATE requests SET status = 'awaiting_dba' WHERE id = %s", (other,))
    sql(client, "DELETE FROM decisions WHERE migration_id = %s", (other_mig,))  # o teste roda como dono do banco
    assert login(client).get(f"{API}/migrations/{other_mig}").json()["check_outdated"] is False
    assert merge(client_as(client, 1002), rid).status_code == 200
    assert client.get(f"{API}/migrations/{other_mig}").json()["check_outdated"] is True
    assert client.get(f"{API}/migrations/{mig}").json()["check_outdated"] is False     # a mergeada não
    queue = client_as(client, 1002).get(f"{API}/review-queue").json()["items"]
    assert next(i for i in queue if i["request"]["id"] == other)["migration"]["check_outdated"] is True
    sql(client, "INSERT INTO check_runs (migration_id, status, result, started_at, finished_at) "
                "VALUES (%s, 'succeeded', %s, now(), now())", (other_mig, Jsonb({"steps": [], "warnings": []})))
    assert client.get(f"{API}/migrations/{other_mig}").json()["check_outdated"] is False


def test_rodar_checks_depois_do_merge_e_recusado(client, provider):
    # O arquivo já está na main: o runner incluiria o changeset duas vezes ("duplicate identifiers").
    rid, mig = approved(client, provider, "C")
    v = merge(client_as(client, 1002), rid).json()["migrations"][0]["release_label"]
    r = client_as(client, 1002).post(f"{API}/migrations/{mig}/check-runs")
    assert v and r.status_code == 409 and f"(versão {v})" in r.json()["detail"]
    assert sql(client, "SELECT count(*) AS n FROM check_runs WHERE migration_id = %s AND status = 'queued'", (mig,))[0]["n"] == 0
