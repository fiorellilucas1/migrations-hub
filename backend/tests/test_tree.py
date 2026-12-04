"""GET /git-tree: branches, commits com o último check, merges e bancos (resposta conferida contra o contrato)."""
from psycopg.types.json import Jsonb

from tests.test_api import API, GUIDED_OK, client_as, user_id
from tests.test_deployments import applied, hub, target  # noqa: F401 (hub é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)


def request(c, title, *, status, reverts=None, login=1001):
    [r] = sql(c, """INSERT INTO requests (requester_id, title, mode, scope, input, status, branch, reverts_version)
                    VALUES (%s, %s, 'guided', 'whitelabel:dev', %s, %s, 'migration/' || gen_random_uuid(), %s) RETURNING id""",
              (user_id(c, login), title, Jsonb(GUIDED_OK), status, reverts))
    return r["id"]


def commit(c, rid, sha, *, check=None, lint=0, version=False):
    [m] = sql(c, f"""INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha
                                             {", version_number, merged_at, merge_commit_sha" if version else ""})
                     VALUES (%s, 'cs', %s, 'whitelabel:dev', 'local://pr', %s
                             {", nextval('migration_version_seq'), now(), %s" if version else ""})
                     RETURNING id, version_number""",
              (rid, f"changelogs/whitelabel-dev/r{rid}_x.yaml", sha * 40, *(["f" * 40] if version else [])))
    if check:
        sql(c, "INSERT INTO check_runs (migration_id, status, result, finished_at) VALUES (%s, %s, %s, now())",
            (m["id"], check, Jsonb({"steps": [], "lint": [{"level": "warning"}] * lint})))
    return m


def test_arvore_com_branch_aberta_merge_e_reversao(hub):
    a = request(hub, "Coluna a", status="merged")
    commit(hub, a, "1", check="failed")
    ma = commit(hub, a, "2", check="succeeded", lint=1, version=True)
    sql(hub, "INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')",
        (ma["id"], user_id(hub, 1002)))
    dev = target(hub, "dev")
    applied(hub, ma["id"], dev)
    b = request(hub, "Reverte coluna a", status="merged", reverts=ma["version_number"])
    mb = commit(hub, b, "3", check="succeeded", version=True)
    o = request(hub, "Aberta", status="awaiting_dba")
    commit(hub, o, "4", check="running")
    request(hub, "Sem commit", status="generation_failed")

    r = client_as(hub, 1001).get(f"{API}/git-tree")
    assert r.status_code == 200
    body = r.json()
    assert body["main_version"] == mb["version_number"]
    mine = [x for x in body["branches"] if x["request_id"] in (a, b, o)]
    assert [x["request_id"] for x in mine] == [o, b, a]          # abertas primeiro, depois da maior versão
    assert all(x["title"] != "Sem commit" for x in body["branches"])
    merged_flags = [x["version_number"] is not None for x in body["branches"]]
    assert merged_flags == sorted(merged_flags)                   # nenhuma aberta depois de uma mergeada

    ba, bb, bo = (next(x for x in mine if x["request_id"] == i) for i in (a, b, o))
    assert [(c["commit_sha"][0], c["check_status"], c["lint_findings"]) for c in ba["commits"]] == \
        [("2", "succeeded", 1), ("1", "failed", 0)]
    assert ba["version_number"] == ma["version_number"] and ba["reverted_by_version"] == mb["version_number"]
    assert ba["approved_by"] == "dba-bia" and ba["applied_on"] == [dev]
    assert bb["reverts_version"] == ma["version_number"] and bb["applied_on"] == []
    assert bo["version_number"] is None and bo["commits"][0]["check_status"] == "running"
    assert any(t["id"] == dev and t["current_version"] == ma["version_number"] for t in body["targets"])


def test_arvore_exige_login(hub):
    hub.cookies.clear()
    assert hub.get(f"{API}/git-tree").status_code == 401
