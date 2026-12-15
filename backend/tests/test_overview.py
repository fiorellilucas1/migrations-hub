"""A home (GET /overview) e as contagens: o que espera por cada pessoa segue as permissões dela."""
import pytest

from tests.test_api import API, client_as, login, new_request, user_id
from tests.test_deployments import applied, hub, merged, target  # noqa: F401 (hub é fixture)
from tests.test_merge import approve, provider, ready_to_approve  # noqa: F401 (provider é fixture)
from tests.test_review import client, sql  # noqa: F401 (client é fixture)
from tests.test_users import make_user


def overview(cli):
    r = cli.get(f"{API}/overview")
    assert r.status_code == 200, r.text
    return r.json()


def waiting(cli, kind):
    return [w for w in overview(cli)["waiting"] if w["kind"] == kind]


@pytest.fixture()
def limpo(hub):  # noqa: F811
    """Os outros testes deixam requisições na fila: tira do caminho (a lista da home corta em 12)."""
    sql(hub, "UPDATE requests SET status = 'merged' WHERE status <> 'merged'")
    sql(hub, "DELETE FROM drift_fixes WHERE status = 'awaiting_dba'")
    yield hub
    sql(hub, "UPDATE requests SET status = 'merged' WHERE status <> 'merged'")


def test_pede_login(client):  # noqa: F811
    client.cookies.clear()
    assert client.get(f"{API}/overview").status_code == 401
    assert client.get(f"{API}/requests/counts").status_code == 401


def counts(cli, **params):
    return cli.get(f"{API}/requests/counts", params=params).json()["counts"]


def test_contagens_de_todas_e_das_minhas(limpo, provider):  # noqa: F811
    cli = login(limpo)
    ready_to_approve(limpo, provider, "Na fila")
    other = client_as(limpo, 1002)
    assert counts(cli)["awaiting_dba"] == 1
    assert counts(cli, mine=True)["awaiting_dba"] == 1
    assert "awaiting_dba" not in counts(other, mine=True)


def test_testada_de_novo_sai_da_fila_em_todo_lugar(limpo, provider):  # noqa: F811
    """O recheck depois de um merge mantém o status awaiting_dba: o menu, a home, a lista e a fila contam igual."""
    dba = client_as(limpo, 1002)
    a, _ = ready_to_approve(limpo, provider, "Continua na fila")
    b, mid = ready_to_approve(limpo, provider, "Testando de novo")
    sql(limpo, "INSERT INTO check_runs (migration_id, status) VALUES (%s, 'queued')", (mid,))   # rodada nova

    queue = [i["request"]["id"] for i in dba.get(f"{API}/review-queue").json()["items"]]
    assert queue == [a]
    assert counts(dba)["awaiting_dba"] == 1 and counts(dba)["checking"] == 1
    o = overview(dba)
    assert (o["stages"]["awaiting_dba"], o["stages"]["in_checks"]) == (1, 1)
    assert [w["request_id"] for w in o["waiting"] if w["kind"] == "review"] == [a]

    def listed(status):
        return {r["id"]: r["retesting"] for r in dba.get(f"{API}/requests", params={"status": status}).json()["items"]}
    assert listed("awaiting_dba") == {a: False}
    assert listed("checking") == {b: True}
    assert dba.get(f"{API}/requests/{b}").json()["retesting"] is True

    sql(limpo, "UPDATE check_runs SET status = 'succeeded', result = '{}' WHERE migration_id = %s AND status = 'queued'", (mid,))
    assert counts(dba)["awaiting_dba"] == 2 and "checking" not in counts(dba)


def test_reprovada_espera_quem_pediu(limpo):
    cli = login(limpo)
    rid = new_request(cli).json()["id"]
    sql(limpo, "UPDATE requests SET status = 'rejected' WHERE id = %s", (rid,))
    assert [w["request_id"] for w in waiting(cli, "fix_request")] == [rid]
    assert waiting(client_as(limpo, 1002), "fix_request") == []
    sql(limpo, "UPDATE requests SET updated_at = now() - interval '40 days' WHERE id = %s", (rid,))
    assert waiting(cli, "fix_request") == []            # abandonada


def test_fila_so_para_quem_aprova_e_sem_a_propria(limpo, provider):  # noqa: F811
    rid, mid = ready_to_approve(limpo, provider, "Revisar isto")
    sql(limpo, """UPDATE check_runs SET status = 'succeeded', result = result || '{"warnings": [{"rule": "irreversible"}]}'
                  WHERE migration_id = %s""", (mid,))
    [w] = waiting(client_as(limpo, 1002), "review")
    assert (w["request_id"], w["who"], w["irreversible"]) == (rid, "dev-ana", True)
    assert overview(client_as(limpo, 1002))["stages"]["awaiting_dba"] == 1
    assert waiting(login(limpo), "review") == []
    sql(limpo, "UPDATE requests SET requester_id = %s WHERE id = %s", (user_id(limpo, 1002), rid))
    assert waiting(client_as(limpo, 1002), "review") == []


def test_aprovada_de_antes_e_versao_aberta_para_quem_pode(limpo, provider):  # noqa: F811
    dba = client_as(limpo, 1002)
    a, _ = ready_to_approve(limpo, provider, "Pôr na versão", jira="DB-777")
    sql(limpo, "UPDATE requests SET status = 'approved' WHERE id = %s", (a,))
    assert a in [w["request_id"] for w in waiting(dba, "merge")]
    assert waiting(login(limpo), "merge") == []
    sql(limpo, "UPDATE requests SET status = 'awaiting_dba' WHERE id = %s", (a,))
    assert approve(dba, a).status_code == 200
    assert waiting(dba, "merge") == []
    [rel] = [w for w in waiting(dba, "close_release") if w["jira_key"] == "DB-777"]
    assert rel["count"] == 1
    assert "approved" in [e["kind"] for e in overview(dba)["events"]]


def test_deploy_respeita_ordem_e_permissao(limpo):
    v, mid = merged(limpo)
    dev, prod = target(limpo, "dev"), target(limpo, "prod")
    gid, _ = make_user(limpo, "dep-home", role="dba", can_deploy_dev=True)
    so_dev, dba = client_as(limpo, gid), client_as(limpo, 1002)
    assert [w["target_database_id"] for w in waiting(dba, "deploy")] == [dev]      # prod espera o dev
    assert waiting(dba, "deploy")[0]["versions"] == [f"v{v}"]
    applied(limpo, mid, dev)
    assert [w["target_database_id"] for w in waiting(dba, "deploy")] == [prod]
    assert waiting(so_dev, "deploy") == []
    out = overview(dba)
    assert out["stages"]["pending_targets"] == 1
    assert out["events"][0]["kind"] in ("deployed", "merged")
    mine = next(m for m in overview(login(limpo))["mine"] if m["release_label"] is None and m["missing_targets"] is not None)
    assert mine["missing_targets"] == 1
