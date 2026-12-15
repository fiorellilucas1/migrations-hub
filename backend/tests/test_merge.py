"""Aprovar já põe na versão: main, changelog.yaml e check desatualizado. Precisa do banco do hub (rodar pelo scripts/test.sh)."""
import subprocess

import pytest
from psycopg.types.json import Jsonb

from app.git import GitError, GitProvider
from app.git.local import LocalGitProvider

from tests.test_api import API, GUIDED_OK, client_as, login, user_id
from tests.test_review import base, client, decide, sql, undo_releases  # noqa: F401 (client é fixture)


def git(repo, *args):
    return subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture()
def provider(client, tmp_path):
    p = LocalGitProvider(tmp_path / "changelogs.git")
    client.app.state.git = p
    yield p
    # Desfaz os merges do teste: os outros testes (runner, worker) leem a "main" pelo banco do hub.
    undo_releases(client)


def check_ok(c, rid, mid):
    """Um check que passou sobre a base de agora, como o runner grava."""
    sql(c, "INSERT INTO check_runs (migration_id, status, result, started_at, finished_at) "
           "VALUES (%s, 'succeeded', %s, now(), now())",
        (mid, Jsonb({"steps": [], "warnings": [], "base": base(c, rid)})))


def ready_to_approve(c, provider, title, *, requester=1001, scope="whitelabel", jira=None):
    """Requisição na Fila do DBA de verdade: branch publicada no Git e check que passou."""
    uid = user_id(c, requester)
    [r] = sql(c, """INSERT INTO requests (requester_id, title, mode, scope, input, status)
                    VALUES (%s, %s, 'guided', %s, %s, 'awaiting_dba') RETURNING id""", (uid, title, scope, Jsonb(GUIDED_OK)))
    rid = r["id"]
    branch, path = f"migration/{rid}-t", f"changelogs/{scope.replace(':', '-')}/r{rid}_t.yaml"
    pub = provider.publish(branch=branch, file_path=path, content=f"# r{rid}\n", message=f"migration: {title}",
                           author_name="Ana", author_email="1001+dev-ana@users.noreply.github.com")
    sql(c, "UPDATE requests SET branch = %s, jira_issue_key = %s, jira_issue_summary = %s WHERE id = %s",
        (branch, jira, f"demanda {jira}" if jira else None, rid))
    [m] = sql(c, """INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha)
                    VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
              (rid, f"r{rid}-t", path, scope, pub.pr_url, pub.commit_sha))
    check_ok(c, rid, m["id"])
    return rid, m["id"]


def approve(cli, rid, *, fresh=True):
    """Aprova e devolve o detalhe da requisição. `fresh`: antes, o novo teste que o runner faria se a base mudou."""
    [m] = sql(cli, "SELECT max(id) AS id FROM migrations WHERE request_id = %s", (rid,))
    if fresh:
        sql(cli, "DELETE FROM check_runs WHERE migration_id = %s AND status = 'queued'", (m["id"],))
        check_ok(cli, rid, m["id"])
    r = decide(cli, m["id"])
    return cli.get(f"{API}/requests/{rid}") if r.status_code == 201 else r


def test_merge_da_versao_na_ordem_e_atualiza_o_changelog(client, provider):
    a, _ = ready_to_approve(client, provider, "A")
    b, _ = ready_to_approve(client, provider, "B", scope="clientea")
    dba = client_as(client, 1002)

    rb = approve(dba, b)                                     # B entra primeiro
    assert rb.status_code == 200, rb.text
    ra = approve(dba, a)
    assert ra.status_code == 200, ra.text
    vb, va = rb.json()["migrations"][0]["version_number"], ra.json()["migrations"][0]["version_number"]
    assert va == vb + 1 and ra.json()["status"] == "merged"

    main = git(provider.repo, "rev-parse", "main")
    assert ra.json()["migrations"][0]["merge_commit_sha"] == main
    assert git(provider.repo, "log", "-1", "--format=%s", main) == f"merge: requisição {a} (versão fechada na aprovação)"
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
        rid, _ = ready_to_approve(client, provider, t)
        assert approve(dba, rid).status_code == 200
    first = login(client).get(f"{API}/versions", params={"limit": 2}).json()
    second = client.get(f"{API}/versions", params={"limit": 2, "cursor": first["next_cursor"]}).json()
    numbers = [v["version_number"] for v in first["items"] + second["items"]]
    assert numbers == sorted(numbers, reverse=True) and len(set(numbers)) == 3
    assert client.get(f"{API}/versions", params={"cursor": "x"}).status_code == 400


def test_aprovada_de_antes_entra_na_versao_pelo_merge(client, provider):
    # `approved` só existe em quem foi aprovada antes de a aprovação já pôr na versão.
    rid, mig = ready_to_approve(client, provider, "A", jira="DB-300")
    dba = client_as(client, 1002)
    merge = lambda cli, i: cli.post(f"{API}/requests/{i}/merge")
    assert merge(dba, rid).status_code == 409                            # ainda na fila
    sql(client, "UPDATE requests SET status = 'approved' WHERE id = %s", (rid,))
    assert merge(login(client), rid).status_code == 403                 # dev
    assert merge(dba, 999999999).status_code == 404
    assert merge(dba, rid).status_code == 409                            # sem decisão (não deveria existir)
    sql(client, "INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')",
        (mig, user_id(client, 1002)))
    sql(client, "UPDATE check_runs SET result = result - 'base' WHERE migration_id = %s", (mig,))
    r = merge(dba, rid)
    assert r.status_code == 409 and "desatualizado" in r.json()["detail"]   # check de antes: sem base
    check_ok(client, rid, mig)
    r = merge(dba, rid)
    assert r.status_code == 200 and r.json()["status"] == "merged" and r.json()["migrations"][0]["release_id"]
    assert merge(dba, rid).status_code == 409                            # já na versão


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
    rid, mig = ready_to_approve(client, provider, "A")
    client.app.state.git = FailingMerge()
    r = approve(client_as(client, 1002), rid)
    assert r.status_code == 502 and "nada foi gravado" in r.json()["detail"]
    [row] = sql(client, "SELECT status FROM requests WHERE id = %s", (rid,))
    [m] = sql(client, "SELECT version_number FROM migrations WHERE id = %s", (mig,))
    assert row["status"] == "awaiting_dba" and m["version_number"] is None
    assert sql(client, "SELECT 1 FROM decisions WHERE migration_id = %s", (mig,)) == []   # nem a aprovação


def queued(c, mig):
    return sql(c, "SELECT count(*) AS n FROM check_runs WHERE migration_id = %s AND status = 'queued'", (mig,))[0]["n"]


def outdated(c, mig):
    return login(c).get(f"{API}/migrations/{mig}").json()["check_outdated"]


def test_aprovar_testa_de_novo_so_as_da_mesma_versao(client, provider):
    dba = client_as(client, 1002)
    a, _ = ready_to_approve(client, provider, "A", jira="DB-310")
    b, mb = ready_to_approve(client, provider, "B", jira="DB-310")
    other, mo = ready_to_approve(client, provider, "Outra demanda", jira="DB-311")
    assert approve(dba, a).status_code == 200
    assert outdated(client, mb) and queued(client, mb) == 1
    assert not outdated(client, mo) and queued(client, mo) == 0          # a versão aberta não muda a main dela
    assert approve(dba, b, fresh=False).status_code == 409               # check na fila
    sql(client, "DELETE FROM check_runs WHERE migration_id = %s AND status = 'queued'", (mb,))
    r = approve(dba, b, fresh=False)
    assert r.status_code == 409 and "desatualizado" in r.json()["detail"]
    [row] = sql(client, "SELECT status FROM requests WHERE id = %s", (b,))
    assert row["status"] == "awaiting_dba"                               # o novo teste não tira da fila nem avisa de novo
    assert approve(dba, b).status_code == 200


def test_mudar_a_main_testa_de_novo_so_os_escopos_que_partem_dela(client, provider):
    dba = client_as(client, 1002)
    wl, mwl = ready_to_approve(client, provider, "WL")
    cl, mcl = ready_to_approve(client, provider, "Cliente", scope="clientea")
    of_client, _ = ready_to_approve(client, provider, "Do cliente", scope="clientea")
    assert approve(dba, of_client).status_code == 200                    # sem demanda: já fecha
    assert outdated(client, mcl) and queued(client, mcl) == 1
    assert not outdated(client, mwl) and queued(client, mwl) == 0
    of_all, mall = ready_to_approve(client, provider, "De todos")
    assert approve(dba, of_all).status_code == 200
    assert outdated(client, mwl) and outdated(client, mcl) and not outdated(client, mall)
    queue = dba.get(f"{API}/review-queue", params={"limit": 100}).json()["items"]
    assert wl not in {i["request"]["id"] for i in queue}                 # fora da fila enquanto o teste não volta


def test_trocar_de_demanda_testa_de_novo(client, provider, monkeypatch):
    from app.routes import requests as req_routes
    rid, mig = ready_to_approve(client, provider, "A", jira="DB-320")
    other, _ = ready_to_approve(client, provider, "B", jira="DB-321")
    assert approve(client_as(client, 1002), other).status_code == 200
    assert not outdated(client, mig)
    monkeypatch.setattr(req_routes, "jira_link", lambda *a, **k: {"key": "DB-321", "summary": "x"})
    assert login(client).patch(f"{API}/requests/{rid}", json={"jira_issue": "DB-321"}).status_code == 200
    assert outdated(client, mig) and queued(client, mig) == 1


def test_rodar_checks_depois_do_merge_e_recusado(client, provider):
    # O arquivo já está na main: o runner incluiria o changeset duas vezes ("duplicate identifiers").
    rid, mig = ready_to_approve(client, provider, "C")
    v = approve(client_as(client, 1002), rid).json()["migrations"][0]["release_label"]
    r = client_as(client, 1002).post(f"{API}/migrations/{mig}/check-runs")
    assert v and r.status_code == 409 and f"(versão {v})" in r.json()["detail"]
    assert sql(client, "SELECT count(*) AS n FROM check_runs WHERE migration_id = %s AND status = 'queued'", (mig,))[0]["n"] == 0
