"""Bancos de destino e deploys pela API (Backend 4c). Quem aplica é o deployer (test_deployer_integration.py);
aqui só a fila: regras, prévia e respostas conferidas contra o contrato. Usa os bancos do seed (clientea dev e prod).
"""
import pytest
from psycopg.types.json import Jsonb

from tests.test_api import API, GUIDED_OK, client_as, login, user_id
from tests.test_review import client, sql  # noqa: F401 (client é fixture)
from tests.test_users import make_user


def _reset(c):
    sql(c, "DELETE FROM deployments")
    sql(c, "UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL "
           "WHERE version_number IS NOT NULL")


@pytest.fixture()
def hub(client):
    """Sem versões nem deploys no começo e no fim (os outros testes leem a `main` pelo banco do hub)."""
    _reset(client)
    yield client
    _reset(client)


def target(c, environment, client_name="clientea"):
    return sql(c, "SELECT id FROM target_databases WHERE client = %s AND environment = %s",
               (client_name, environment))[0]["id"]


def merged(c, scope="whitelabel", generated_sql="CREATE TABLE iam.t (id int);"):
    """Migration mergeada, com versão e um check que gerou SQL. Devolve (version_number, migration_id)."""
    [r] = sql(c, """INSERT INTO requests (requester_id, title, mode, scope, input, status)
                    VALUES (%s, 'Versão de teste', 'guided', %s, %s, 'merged') RETURNING id""",
              (user_id(c, 1001), scope, Jsonb(GUIDED_OK)))
    [m] = sql(c, """INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha,
                                            version_number, merged_at, merge_commit_sha)
                    VALUES (%s, %s, %s, %s, 'local://pr', %s, nextval('migration_version_seq'), now(), %s)
                    RETURNING id, version_number""",
              (r["id"], f"r{r['id']}-t", f"changelogs/{scope.replace(':', '-')}/r{r['id']}_t.yaml", scope,
               "a" * 40, "b" * 40))
    sql(c, "INSERT INTO check_runs (migration_id, status, result, started_at, finished_at) "
           "VALUES (%s, 'succeeded', %s, now(), now())", (m["id"], Jsonb({"steps": [], "generated_sql": generated_sql})))
    return m["version_number"], m["id"]


def applied(c, migration_id, target_id):
    sql(c, """INSERT INTO deployments (migration_id, target_database_id, kind, status, executed_by, finished_at)
              VALUES (%s, %s, 'apply', 'succeeded', %s, now())""", (migration_id, target_id, user_id(c, 1002)))


def deploy(cli, target_id, to_version):
    return cli.post(f"{API}/deployments", json={"target_database_id": target_id, "to_version": to_version})


def by_id(items, i):
    return next(x for x in items if x["id"] == i)


def test_bancos_com_versao_atual_e_pendentes_por_escopo(hub):
    v1, m1 = merged(hub)
    merged(hub, scope="clientea")
    merged(hub, scope="outro")                      # não vale para o clientea
    dev, prod = target(hub, "dev"), target(hub, "prod")
    applied(hub, m1, dev)

    items = login(hub).get(f"{API}/target-databases", params={"client": "clientea"}).json()["items"]
    assert (by_id(items, dev)["current_version"], by_id(items, dev)["pending_count"]) == (v1, 1)
    assert (by_id(items, prod)["current_version"], by_id(items, prod)["pending_count"]) == (None, 2)
    only_prod = hub.get(f"{API}/target-databases", params={"environment": "prod"}).json()["items"]
    assert [t["id"] for t in only_prod] == [prod]

    am = hub.get(f"{API}/target-databases/{dev}/applied-migrations").json()["items"]
    assert [(a["version_number"], a["scope"]) for a in am] == [(v1, "whitelabel")]
    assert hub.get(f"{API}/target-databases/999999/applied-migrations").status_code == 404


def test_previa_lista_o_que_o_deploy_aplicaria_com_o_sql(hub):
    v1, _ = merged(hub, generated_sql="CREATE TABLE iam.a (id int);")
    v2, _ = merged(hub, scope="clientea", generated_sql="CREATE TABLE iam.b (id int);")
    merged(hub, scope="outro")
    v4, _ = merged(hub)
    dev = target(hub, "dev")
    cli = login(hub)

    full = cli.get(f"{API}/target-databases/{dev}/pending").json()["items"]
    assert [p["version_number"] for p in full] == [v1, v2, v4]
    upto = cli.get(f"{API}/target-databases/{dev}/pending", params={"to_version": v2}).json()["items"]
    assert [(p["version_number"], p["generated_sql"]) for p in upto] == [
        (v1, "CREATE TABLE iam.a (id int);"), (v2, "CREATE TABLE iam.b (id int);")]
    assert upto[1]["scope"] == "clientea" and upto[1]["title"] == "Versão de teste"
    assert cli.get(f"{API}/target-databases/{dev}/pending", params={"to_version": 0}).status_code == 400


def test_deploy_cria_um_por_versao_em_ordem(hub):
    v1, m1 = merged(hub)
    v2, m2 = merged(hub, scope="clientea")
    merged(hub)                                            # acima de to_version: fica de fora
    dev = target(hub, "dev")
    dba = client_as(hub, 1002)

    r = deploy(dba, dev, v2)
    assert r.status_code == 202, r.text
    items = r.json()["items"]
    assert [(d["version_number"], d["migration_id"], d["status"], d["kind"]) for d in items] == [
        (v1, m1, "queued", "apply"), (v2, m2, "queued", "apply")]
    assert items[0]["executed_by"]["github_login"] == "dba-bia" and items[0]["target_database_id"] == dev

    again = deploy(dba, dev, v2)
    assert again.status_code == 409 and "na fila ou rodando" in again.json()["detail"]

    listed = dba.get(f"{API}/deployments", params={"target_database_id": dev}).json()
    assert [d["id"] for d in listed["items"]] == [items[1]["id"], items[0]["id"]]   # mais novo primeiro
    page = dba.get(f"{API}/deployments", params={"limit": 1}).json()
    assert len(page["items"]) == 1 and page["next_cursor"] == str(items[1]["id"])
    rest = dba.get(f"{API}/deployments", params={"limit": 1, "cursor": page["next_cursor"]}).json()
    assert rest["items"][0]["id"] == items[0]["id"]
    assert dba.get(f"{API}/deployments", params={"version_number": v1}).json()["items"][0]["id"] == items[0]["id"]
    assert dba.get(f"{API}/deployments", params={"status": "succeeded"}).json()["items"] == []
    one = dba.get(f"{API}/deployments/{items[0]['id']}").json()
    assert one["status"] == "queued" and one["log"] is None
    assert dba.get(f"{API}/deployments/999999").status_code == 404
    assert dba.get(f"{API}/deployments", params={"cursor": "x"}).status_code == 400


def test_o_prod_recebe_as_mesmas_versoes_depois_do_dev(hub):
    """A versão é do escopo, não do ambiente: o prod recebe as mesmas do dev (whitelabel e do cliente), depois do dev."""
    v1, m1 = merged(hub)                                # whitelabel
    v2, m2 = merged(hub, scope="clientea")
    dev, prod = target(hub, "dev"), target(hub, "prod")
    dba = client_as(hub, 1002)
    assert deploy(dba, prod, v2).status_code == 409    # antes do dev
    applied(hub, m1, dev)
    applied(hub, m2, dev)
    r = deploy(dba, prod, v2)
    assert r.status_code == 202, r.text
    assert [d["version_number"] for d in r.json()["items"]] == [v1, v2]


def test_versao_sem_ambiente_vale_para_todos_os_ambientes(hub):
    """`clientea` vale para o clientea em todos os ambientes; `whitelabel`, para todos os bancos. A mesma versão vai
    para o dev e para o prod pelo deploy, sem requisição nova."""
    v1, _ = merged(hub, scope="clientea")
    v2, _ = merged(hub, scope="whitelabel")
    v3, _ = merged(hub, scope="outro")                 # outro cliente: não vale para o clientea
    dev, prod = target(hub, "dev"), target(hub, "prod")
    dba = client_as(hub, 1002)
    for t in (dev, prod):
        pend = [p["version_number"] for p in dba.get(f"{API}/target-databases/{t}/pending").json()["items"]]
        assert v1 in pend and v2 in pend and v3 not in pend
    m = dba.get(f"{API}/version-matrix").json()
    for t in (x for x in m["targets"] if x["id"] in (dev, prod)):
        cells = {c["version_number"]: c["state"] for c in t["cells"]}
        ready = "pending" if t["id"] == dev else "blocked"         # o prod espera o dev (fase 2)
        assert (cells[v1], cells[v2], cells[v3]) == (ready, ready, "not_applicable")


def test_ordem_de_promocao_e_furar_a_ordem(hub):
    """Uma versão do cliente só vai para o prod depois do dev; um DBA fura com motivo; outro papel não fura."""
    v, m = merged(hub, scope="clientea")
    dev, prod = target(hub, "dev"), target(hub, "prod")
    dba = client_as(hub, 1002)
    [pend] = dba.get(f"{API}/target-databases/{prod}/pending").json()["items"]
    assert pend["blocked_reason"] == "espera dev: falta em clientea/dev"
    cell = next(c for t in dba.get(f"{API}/version-matrix").json()["targets"] if t["id"] == prod
                for c in t["cells"] if c["version_number"] == v)
    assert (cell["state"], cell["reason"]) == ("blocked", "espera dev: falta em clientea/dev")

    r = deploy(dba, prod, v)
    assert r.status_code == 409 and f"v{v}: espera dev: falta em clientea/dev" in r.json()["detail"]
    gid, _ = make_user(hub, f"deployer-{v}", role="dev", can_deploy_prod=True)
    r = client_as(hub, gid).post(f"{API}/deployments", json={"target_database_id": prod, "to_version": v,
                                                              "override_reason": "hotfix"})
    assert r.status_code == 403 and "Só DBA" in r.json()["detail"]
    assert dba.post(f"{API}/deployments", json={"target_database_id": prod, "to_version": v,
                                                "override_reason": "   "}).status_code == 400
    r = dba.post(f"{API}/deployments", json={"target_database_id": prod, "to_version": v, "override_reason": "hotfix"})
    assert r.status_code == 202, r.text
    assert [d["override_reason"] for d in r.json()["items"]] == ["hotfix"]
    sql(hub, "DELETE FROM deployments")

    applied(hub, m, dev)                                   # no dev: o prod libera, sem motivo
    assert dba.get(f"{API}/target-databases/{prod}/pending").json()["items"][0]["blocked_reason"] is None
    r = deploy(dba, prod, v)
    assert r.status_code == 202 and r.json()["items"][0]["override_reason"] is None


def test_regras_do_post(hub):
    v1, m1 = merged(hub)
    dev = target(hub, "dev")
    dba = client_as(hub, 1002)

    assert deploy(client_as(hub, 1001), dev, v1).status_code == 403          # dev não faz deploy
    assert deploy(dba, 999999, v1).status_code == 404
    r = deploy(dba, dev, v1 + 1000)
    assert r.status_code == 409 and "não existe" in r.json()["detail"]
    bad = dba.post(f"{API}/deployments", json={"target_database_id": dev, "to_version": v1, "wave": 1})
    assert bad.status_code == 400
    applied(hub, m1, dev)
    r = deploy(dba, dev, v1)
    assert r.status_code == 409 and "Nada pendente" in r.json()["detail"]


def test_versao_de_outro_cliente_nao_entra(hub):
    v1, _ = merged(hub, scope="outro")
    r = deploy(client_as(hub, 1002), target(hub, "dev"), v1)
    assert r.status_code == 409 and "Nada pendente" in r.json()["detail"]


# --- rollback (Backend 4d) ---------------------------------------------------

def rollback(cli, target_id, to_version):
    return cli.post(f"{API}/target-databases/{target_id}/rollback", json={"to_version": to_version})


def test_rollback_cria_um_por_versao_da_maior_para_a_menor(hub):
    v1, m1 = merged(hub)
    v2, m2 = merged(hub)
    v3, m3 = merged(hub)
    dev, prod = target(hub, "dev"), target(hub, "prod")
    for m in (m1, m2, m3):
        applied(hub, m, dev)
    dba = client_as(hub, 1002)

    r = rollback(dba, dev, v1)
    assert r.status_code == 202, r.text
    items = r.json()["items"]
    assert [(d["version_number"], d["migration_id"], d["kind"], d["status"]) for d in items] == [
        (v3, m3, "rollback", "queued"), (v2, m2, "rollback", "queued")]
    assert items[0]["executed_by"]["github_login"] == "dba-bia"
    again = rollback(dba, dev, v1)
    assert again.status_code == 409 and "na fila ou rodando" in again.json()["detail"]
    assert deploy(dba, dev, v3).status_code == 409                       # nem deploy, com rollback na fila

    # o deployer terminou: o estado do banco vem da applied_migrations
    sql(hub, "UPDATE deployments SET status = 'succeeded', finished_at = now() WHERE id = ANY(%s)",
        ([d["id"] for d in items],))
    t = by_id(dba.get(f"{API}/target-databases").json()["items"], dev)
    assert (t["current_version"], t["pending_count"]) == (v1, 2)
    pend = dba.get(f"{API}/target-databases/{dev}/pending").json()["items"]
    assert [p["version_number"] for p in pend] == [v2, v3]              # voltam a ser pendentes
    r = deploy(dba, prod, v3)                                            # o prod espera o dev ter a versão
    assert r.status_code == 409 and "espera dev" in r.json()["detail"]
    assert [d["kind"] for d in dba.get(f"{API}/deployments", params={"target_database_id": dev}).json()["items"]][:2] == [
        "rollback", "rollback"]


def test_rollback_ate_zero_desfaz_tudo(hub):
    v1, m1 = merged(hub)
    v2, m2 = merged(hub)
    dev = target(hub, "dev")
    applied(hub, m1, dev)
    applied(hub, m2, dev)
    r = rollback(client_as(hub, 1002), dev, 0)
    assert r.status_code == 202, r.text
    assert [d["version_number"] for d in r.json()["items"]] == [v2, v1]


def test_regras_do_rollback(hub):
    v1, m1 = merged(hub)
    dev, prod = target(hub, "dev"), target(hub, "prod")
    applied(hub, m1, dev)
    dba = client_as(hub, 1002)

    assert rollback(client_as(hub, 1001), dev, 0).status_code == 403
    assert rollback(dba, 999999, 0).status_code == 404
    r = rollback(dba, dev, v1)
    assert r.status_code == 409 and r.json()["detail"].startswith(f"O banco está na versão {v1};")
    r = rollback(dba, prod, 0)
    assert r.status_code == 409 and r.json()["detail"].startswith("O banco está na versão 0;")
    assert rollback(dba, dev, -1).status_code == 400
    assert dba.post(f"{API}/target-databases/{dev}/rollback", json={"to_version": 0, "acknowledge_irreversible": True}).status_code == 400


# --- matriz de versões ---------------------------------------------------------

def deployment_row(c, migration_id, target_id, status, kind="apply"):
    sql(c, """INSERT INTO deployments (migration_id, target_database_id, kind, status, executed_by, finished_at)
              VALUES (%s, %s, %s, %s, %s, CASE WHEN %s IN ('succeeded', 'failed') THEN now() END)""",
        (migration_id, target_id, kind, status, user_id(c, 1002), status))


def test_matriz_estado_de_cada_versao_em_cada_banco(hub):
    dev, prod = target(hub, "dev"), target(hub, "prod")
    v1, m1 = merged(hub)                              # whitelabel: aplicada no dev; no prod, pendente
    v2, m2 = merged(hub, scope="clientea")            # do cliente: na fila no prod (furando a ordem)
    v3, _ = merged(hub, scope="outro")                # de outro cliente: não se aplica
    v4, m4 = merged(hub)                              # whitelabel: falhou no dev; o prod espera
    v5, m5 = merged(hub)                              # whitelabel: aplicada e depois desfeita no dev = pendente
    applied(hub, m1, dev)
    deployment_row(hub, m2, prod, "queued")
    deployment_row(hub, m4, dev, "failed")
    applied(hub, m5, dev)
    deployment_row(hub, m5, dev, "succeeded", kind="rollback")

    r = client_as(hub, 1001).get(f"{API}/version-matrix")   # dev também vê
    assert r.status_code == 200
    body = r.json()
    assert [v["version_number"] for v in body["versions"]] == [v5, v4, v3, v2, v1]
    states = {t["environment"]: {c["version_number"]: c["state"] for c in t["cells"]}
              for t in body["targets"] if t["client"] == "clientea"}
    assert states["dev"] == {v5: "pending", v4: "failed", v3: "not_applicable", v2: "pending", v1: "applied"}
    assert states["prod"] == {v5: "blocked", v4: "blocked", v3: "not_applicable", v2: "running", v1: "pending"}
    dev_row = next(t for t in body["targets"] if t["id"] == dev)
    assert dev_row["current_version"] == v1 and dev_row["pending_count"] == 3


def test_matriz_sem_versoes(hub):
    body = client_as(hub, 1001).get(f"{API}/version-matrix").json()
    assert body["versions"] == [] and all(t["cells"] == [] for t in body["targets"])


def test_matriz_exige_login(hub):
    hub.cookies.clear()
    assert hub.get(f"{API}/version-matrix").status_code == 401



# --- reverter para a frente -----------------------------------------------------

def merged_with(c, mode, inp, result):
    """Versão mergeada com a entrada e o resultado de check dados. Devolve (version_number, migration_id)."""
    [r] = sql(c, """INSERT INTO requests (requester_id, title, mode, scope, input, status)
                    VALUES (%s, 'Coluna x', %s, 'whitelabel', %s, 'merged') RETURNING id""",
              (user_id(c, 1001), mode, Jsonb(inp)))
    [m] = sql(c, """INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha,
                                            version_number, merged_at, merge_commit_sha)
                    VALUES (%s, %s, %s, 'whitelabel', 'local://pr', %s, nextval('migration_version_seq'), now(), %s)
                    RETURNING id, version_number""",
              (r["id"], f"r{r['id']}-x", f"changelogs/whitelabel/r{r['id']}_x.sql", "a" * 40, "b" * 40))
    sql(c, "INSERT INTO check_runs (migration_id, status, result, started_at, finished_at) "
           "VALUES (%s, 'succeeded', %s, now(), now())", (m["id"], Jsonb(result)))
    return m["version_number"], m["id"]


@pytest.fixture()
def no_reverts(hub):
    yield hub
    sql(hub, "DELETE FROM decisions WHERE migration_id IN (SELECT m.id FROM migrations m JOIN requests r ON r.id = m.request_id WHERE r.reverts_version IS NOT NULL)")
    sql(hub, "DELETE FROM check_runs WHERE migration_id IN (SELECT m.id FROM migrations m JOIN requests r ON r.id = m.request_id WHERE r.reverts_version IS NOT NULL)")
    sql(hub, "DELETE FROM migrations WHERE request_id IN (SELECT id FROM requests WHERE reverts_version IS NOT NULL)")
    sql(hub, "DELETE FROM requests WHERE reverts_version IS NOT NULL")


def test_reverter_versao_do_modo_sql_troca_sql_e_rollback(no_reverts):
    hub = no_reverts
    v, _ = merged_with(hub, "sql", {"sql": "ALTER TABLE iam.member ADD x int;", "rollback_sql": "ALTER TABLE iam.member DROP COLUMN x;"},
                       {"steps": [], "generated_sql": "ALTER TABLE iam.member ADD x int;"})
    r = client_as(hub, 1002).post(f"{API}/versions/{v}/revert")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["title"] == f"Reverte v{v}: Coluna x" and body["mode"] == "sql" and body["reverts_version"] == v
    assert body["input"] == {"sql": "ALTER TABLE iam.member DROP COLUMN x;", "rollback_sql": "ALTER TABLE iam.member ADD x int;"}
    assert body["requester"]["github_login"] == "dba-bia" and body["status"] == "awaiting_publish"
    # uma segunda reversão da mesma versão é recusada
    again = client_as(hub, 1002).post(f"{API}/versions/{v}/revert")
    assert again.status_code == 409 and f"#{body['id']}" in again.json()["detail"]


def test_reverter_versao_do_modo_guiado_usa_o_rollback_do_check(no_reverts):
    hub = no_reverts
    v, _ = merged_with(hub, "guided", GUIDED_OK, {"steps": [], "generated_sql": "ALTER TABLE iam.member ADD email VARCHAR(255);",
                                                  "rollback_sql": "ALTER TABLE iam.member DROP COLUMN email;"})
    body = client_as(hub, 1002).post(f"{API}/versions/{v}/revert").json()
    assert body["input"] == {"sql": "ALTER TABLE iam.member DROP COLUMN email;",
                             "rollback_sql": "ALTER TABLE iam.member ADD email VARCHAR(255);"}


def test_reverter_guiada_sem_rollback_guardado_e_409(no_reverts):
    v, _ = merged(no_reverts)   # check sem rollback_sql (anterior à captura)
    r = client_as(no_reverts, 1002).post(f"{API}/versions/{v}/revert")
    assert r.status_code == 409 and "modo SQL" in r.json()["detail"]


def test_reverter_regras(no_reverts):
    hub = no_reverts
    assert client_as(hub, 1002).post(f"{API}/versions/999999/revert").status_code == 404
    v, _ = merged(hub)
    assert client_as(hub, 1001).post(f"{API}/versions/{v}/revert").status_code == 403   # dev não reverte


def test_aplicadas_mostram_titulo_e_reversao(no_reverts):
    hub = no_reverts
    dev = target(hub, "dev")
    v, m = merged_with(hub, "sql", {"sql": "ALTER TABLE iam.member ADD x int;", "rollback_sql": "ALTER TABLE iam.member DROP COLUMN x;"},
                       {"steps": [], "generated_sql": "x"})
    applied(hub, m, dev)
    rev = client_as(hub, 1002).post(f"{API}/versions/{v}/revert").json()
    [row] = [a for a in client_as(hub, 1001).get(f"{API}/target-databases/{dev}/applied-migrations").json()["items"]
             if a["version_number"] == v]
    assert (row["title"], row["revert_request_id"], row["reverted_by"]) == ("Coluna x", rev["id"], None)


def test_andamento_do_lote_por_versao(hub):
    """Conta o lote inteiro no servidor: a lista de deploys é paginada e não serve para isso."""
    ids = [merged(hub) for _ in range(3)]
    dev = target(hub, "dev")
    dba = client_as(hub, 1002)
    url = f"{API}/target-databases/{dev}/deploy-progress"
    assert dba.get(url).json() == {"progress": None}
    assert dba.get(f"{API}/target-databases/999999/deploy-progress").status_code == 404
    applied(hub, ids[0][1], dev)                        # um lote anterior não entra na conta
    items = deploy(dba, dev, ids[2][0]).json()["items"]
    first, second = (d["id"] for d in items)

    p = dba.get(url).json()["progress"]
    assert (p["kind"], p["status"], p["done"], p["total"], p["current"]) == ("apply", "queued", 0, 2, None)
    sql(hub, "UPDATE deployments SET status = 'running' WHERE id = %s", (first,))
    p = dba.get(url).json()["progress"]
    assert (p["status"], p["current"]["deployment_id"]) == ("running", first)
    sql(hub, "UPDATE deployments SET status = 'succeeded' WHERE id = %s", (first,))
    p = dba.get(url).json()["progress"]                 # entre uma e outra: segue rodando
    assert (p["status"], p["done"], p["current"]["deployment_id"]) == ("running", 1, second)
    assert p["releases"] == [{"release_id": None, "release_label": None, "total": 2, "done": 1}]
    sql(hub, "UPDATE deployments SET status = 'succeeded' WHERE id = %s", (second,))
    p = dba.get(url).json()["progress"]
    assert (p["status"], p["done"], p["current"]) == ("succeeded", 2, None)


def test_andamento_aponta_a_que_falhou(hub):
    ids = [merged(hub) for _ in range(2)]
    dev = target(hub, "dev")
    dba = client_as(hub, 1002)
    first, second = (d["id"] for d in deploy(dba, dev, ids[1][0]).json()["items"])
    sql(hub, "UPDATE deployments SET status = 'failed' WHERE id = %s", (first,))
    sql(hub, "UPDATE deployments SET status = 'canceled' WHERE id = %s", (second,))
    p = dba.get(f"{API}/target-databases/{dev}/deploy-progress").json()["progress"]
    assert (p["status"], p["done"], p["current"]["deployment_id"]) == ("failed", 0, first)
