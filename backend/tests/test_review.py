"""Revisão do DBA: fila, aprovar/reprovar, "testar agora" e correção depois da decisão.

As respostas também são conferidas contra o contrato (CheckedClient).
"""
import os

import pytest
from psycopg.types.json import Jsonb

from app import releases
from app.git.local import LocalGitProvider
from app.main import create_app
from tests.test_api import API, GUIDED_OK, CheckedClient, client_as, login, user_id

IRREVERSIBLE = {"rule": "irreversible", "level": "warning", "statement": "ALTER TABLE iam.member DROP COLUMN name",
                "message": "Operação irreversível: o rollback recria a estrutura, mas não os dados"}


@pytest.fixture()
def client(tmp_path):
    assert os.environ.get("HUB_COOKIE_SECURE") == "false"
    with CheckedClient(create_app()) as c:
        with c.app.state.pool.connection() as conn:
            conn.execute("""INSERT INTO users (github_id, github_login, name, role, can_approve, can_create, can_merge,
                                               can_deploy_dev, can_deploy_stg, can_deploy_prod)
                            VALUES (1003, 'dba-caio', 'Caio (dba sem aprovação)', 'dba', false, true, true, true, true, true),
                                   (1004, 'dba-duda', 'Duda (dba)', 'dba', true, true, true, true, true, true)
                            ON CONFLICT (github_id) DO NOTHING""")
        c.app.state.git = LocalGitProvider(tmp_path / "changelogs.git")
        yield c
        undo_releases(c)


def undo_releases(c):
    """Desfaz as versões do teste: os outros testes (runner, worker, deploy) leem a "main" pelo banco do hub."""
    sql(c, "UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL, release_id = NULL "
           "WHERE release_id IS NOT NULL")
    sql(c, "UPDATE requests SET reverts_release_id = NULL WHERE reverts_release_id IS NOT NULL")
    sql(c, "UPDATE releases SET parent_id = NULL, patch = 0, status = 'open', major = NULL, minor = NULL, jira_key = NULL")
    sql(c, "DELETE FROM releases")


def base(c, request_id):
    """A base de agora (a que o runner guardaria no check)."""
    with c.app.state.pool.connection() as conn:
        return releases.check_base(conn, request_id)


def sql(c, query, params=()):
    with c.app.state.pool.connection() as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else None


def ready(c, *, requester=1001, warnings=(), check_status="succeeded", status="awaiting_dba", sha="a"):
    """Uma requisição com um commit e um check terminado, pronta para o DBA (ou não, conforme os parâmetros)."""
    uid = user_id(c, requester)
    [r] = sql(c, """INSERT INTO requests (requester_id, title, mode, scope, input, status, branch)
                    VALUES (%s, 'Adicionar email', 'guided', 'whitelabel', %s, %s, 'migration/x-' || gen_random_uuid())
                    RETURNING id""", (uid, Jsonb(GUIDED_OK), status))
    m = new_commit(c, r["id"], sha)
    [b] = sql(c, "SELECT branch FROM requests WHERE id = %s", (r["id"],))
    c.app.state.git.publish(branch=b["branch"], file_path=f"changelogs/whitelabel/r{r['id']}.yaml", content="x",
                            message="t", author_name="Ana", author_email="a@example.com")
    sql(c, "INSERT INTO check_runs (migration_id, status, result) VALUES (%s, %s, %s)",
        (m, check_status, Jsonb({"steps": [], "generated_sql": "ALTER TABLE iam.member ADD email varchar(255);",
                                 "warnings": list(warnings), "lint": list(warnings), "base": base(c, r["id"])})))
    return r["id"], m


def new_commit(c, request_id, sha):
    [m] = sql(c, """INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha)
                    VALUES (%s, 'cs', 'changelogs/whitelabel/x.yaml', 'whitelabel', 'local:x', %s) RETURNING id""",
              (request_id, (sha * 40)[:40]))
    return m["id"]


def status(c, request_id):
    return sql(c, "SELECT status FROM requests WHERE id = %s", (request_id,))[0]["status"]


def decide(cli, migration_id, decision="approved", reason="ok", **extra):
    return cli.post(f"{API}/migrations/{migration_id}/decisions", json={"decision": decision, "reason": reason, **extra})


# --- fila ------------------------------------------------------------------

def test_fila_so_para_dba(client):
    assert login(client).get(f"{API}/review-queue").status_code == 403


def test_fila_mostra_so_o_que_esta_pronto(client):
    ok_req, ok_mig = ready(client, warnings=[IRREVERSIBLE])
    failed_req, _ = ready(client, check_status="failed", sha="b")
    old_req, _ = ready(client, sha="c")
    new_commit(client, old_req, "d")                        # o commit mais recente ainda não tem check
    decided_req, decided_mig = ready(client, sha="e")
    sql(client, "INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'rejected', 'dba', %s, 'x')",
        (decided_mig, user_id(client, 1002)))

    dba = client_as(client, 1002)
    items, cursor = [], None
    while True:  # percorre todas as páginas (outros testes também deixam requisições na fila)
        params = {"limit": 50, **({"cursor": cursor} if cursor else {})}
        page = dba.get(f"{API}/review-queue", params=params).json()
        items += page["items"]
        cursor = page["next_cursor"]
        if not cursor:
            break
    by_request = {i["request"]["id"]: i for i in items}
    assert ok_req in by_request
    assert not {failed_req, old_req, decided_req} & set(by_request)
    item = by_request[ok_req]
    assert item["migration"]["id"] == ok_mig
    assert item["migration"]["warnings"][0]["rule"] == "irreversible"
    assert item["migration"]["generated_sql"].startswith("ALTER TABLE")


# --- decisão ---------------------------------------------------------------

def test_aprovar(client):
    req, mig = ready(client)
    r = decide(client_as(client, 1002), mig, reason="Revisado, ok")
    assert r.status_code == 201
    body = r.json()
    assert (body["decision"], body["origin"], body["user"]["github_login"]) == ("approved", "dba", "dba-bia")
    assert status(client, req) == "merged"
    assert decide(client_as(client, 1004), mig).status_code == 409   # já decidido


def test_reprovar(client):
    req, mig = ready(client)
    assert decide(client_as(client, 1002), mig, "rejected", "Falta índice").status_code == 201
    assert status(client, req) == "rejected"


@pytest.mark.parametrize("github_id, motivo", [(1001, "dev"), (1003, "dba sem can_approve")])
def test_quem_nao_pode_decidir(client, github_id, motivo):
    _, mig = ready(client)
    assert decide(client_as(client, github_id), mig).status_code == 403, motivo


def test_quem_pediu_nao_aprova_mas_pode_reprovar(client):
    req, mig = ready(client, requester=1002)
    dba = client_as(client, 1002)
    r = decide(dba, mig)
    assert r.status_code == 403 and "própria" in r.json()["detail"]
    assert decide(dba, mig, "rejected", "Eu mesmo achei um erro").status_code == 201
    assert status(client, req) == "rejected"


def test_quem_tem_auto_aprovar_aprova_a_propria(client):
    req, mig = ready(client, requester=1002)
    with client.app.state.pool.connection() as conn:
        conn.execute("UPDATE users SET can_self_approve = true WHERE github_id = 1002")
    try:
        assert decide(client_as(client, 1002), mig).status_code == 201
        assert status(client, req) == "merged"
    finally:
        with client.app.state.pool.connection() as conn:
            conn.execute("UPDATE users SET can_self_approve = false WHERE github_id = 1002")


def test_irreversivel_exige_confirmacao(client):
    req, mig = ready(client, warnings=[IRREVERSIBLE])
    dba = client_as(client, 1002)
    r = decide(dba, mig)
    assert r.status_code == 409 and "acknowledge_irreversible" in r.json()["detail"]
    assert status(client, req) == "awaiting_dba"
    assert decide(dba, mig, "rejected", "Não pode apagar").status_code == 201  # reprovar não precisa confirmar


def test_irreversivel_com_confirmacao(client):
    req, mig = ready(client, warnings=[IRREVERSIBLE])
    assert decide(client_as(client, 1002), mig, acknowledge_irreversible=True).status_code == 201
    assert status(client, req) == "merged"


def test_commit_antigo_nao_pode_ser_decidido(client):
    req, old = ready(client)
    new_commit(client, req, "f")
    r = decide(client_as(client, 1002), old)
    assert r.status_code == 409 and "mais recente" in r.json()["detail"]


def test_check_que_nao_passou_nao_pode_ser_aprovado(client):
    _, mig = ready(client, check_status="failed")
    assert decide(client_as(client, 1002), mig).status_code == 409


def test_requisicao_fora_de_awaiting_dba(client):
    _, mig = ready(client, status="awaiting_checks")
    assert decide(client_as(client, 1002), mig).status_code == 409


def test_motivo_obrigatorio_e_404(client):
    _, mig = ready(client)
    dba = client_as(client, 1002)
    assert decide(dba, mig, reason="   ").status_code == 400
    assert dba.post(f"{API}/migrations/{mig}/decisions", json={"decision": "approved"}).status_code == 400
    assert decide(dba, 999999999).status_code == 404


# --- testar agora ----------------------------------------------------------

def test_testar_agora(client):
    req, mig = ready(client, status="rejected", check_status="failed")   # reprovado automaticamente
    assert login(client).post(f"{API}/migrations/{mig}/check-runs").status_code == 403
    dba = client_as(client, 1002)
    r = dba.post(f"{API}/migrations/{mig}/check-runs")
    assert r.status_code == 202 and r.json()["status"] == "queued"
    assert r.json()["requested_by"]["github_login"] == "dba-bia"
    runs = login(client).get(f"{API}/requests/{req}").json()["migrations"][0]["check_runs"]
    assert [x["requested_by"] and x["requested_by"]["github_login"] for x in runs] == ["dba-bia", None]
    assert status(client, req) == "awaiting_checks"                    # o novo resultado vale para a requisição
    assert dba.post(f"{API}/migrations/{mig}/check-runs").status_code == 409   # já tem um na fila
    assert dba.post(f"{API}/migrations/999999999/check-runs").status_code == 404


def test_testar_agora_depois_de_decisao_do_dba_nao_muda_status(client):
    req, mig = ready(client)
    dba = client_as(client, 1002)
    sql(client, "INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')",
        (mig, user_id(client, 1002)))
    sql(client, "UPDATE requests SET status = 'approved' WHERE id = %s", (req,))   # aprovada antes desta mudança
    assert dba.post(f"{API}/migrations/{mig}/check-runs").status_code == 202
    assert status(client, req) == "approved"


def test_get_migration(client):
    _, mig = ready(client, warnings=[IRREVERSIBLE])
    body = login(client).get(f"{API}/migrations/{mig}").json()
    assert body["id"] == mig and body["is_latest_commit"] and body["latest_check_status"] == "succeeded"
    assert body["warnings"][0]["rule"] == "irreversible"
    assert client.get(f"{API}/migrations/999999999").status_code == 404


# --- correção --------------------------------------------------------------

@pytest.mark.parametrize("st", ["rejected", "awaiting_dba", "approved"])
def test_correcao_permitida(client, st):
    req, _ = ready(client, status=st)
    r = login(client).patch(f"{API}/requests/{req}", json={"title": "Adicionar email (corrigido)"})
    assert r.status_code == 200 and r.json()["status"] == "awaiting_publish"


@pytest.mark.parametrize("st", ["awaiting_publish", "awaiting_checks", "checking", "merged"])
def test_correcao_bloqueada(client, st):
    req, _ = ready(client, status=st)
    assert login(client).patch(f"{API}/requests/{req}", json={"title": "x"}).status_code == 409
