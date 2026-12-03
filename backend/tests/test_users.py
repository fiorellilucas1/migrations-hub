"""Tela Gestão (GET/PATCH /users) e as permissões próprias: can_create, can_merge e can_deploy_<env>."""
import uuid

import pytest
from fastapi import HTTPException

from app.auth import require_deploy
from tests.test_api import API, client, client_as, login, new_request  # noqa: F401 (fixture)


def sql(c, query, params=()):
    with c.app.state.pool.connection() as conn:
        cur = conn.execute(query, params)
        return cur.fetchall() if cur.description else None


def make_user(c, login_, role="dev", **flags):
    gid = uuid.uuid4().int % 10**9 + 2 * 10**9
    cols = {"github_id": gid, "github_login": login_, "name": login_.title(), "role": role, **flags}
    sql(c, f"INSERT INTO users ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", list(cols.values()))
    return gid, sql(c, "SELECT id FROM users WHERE github_id = %s", (gid,))[0]["id"]


@pytest.fixture()
def gestor(client):  # noqa: F811
    gid, uid = make_user(client, f"gestor-{uuid.uuid4().hex[:6]}", role="dba", can_manage_users=True)
    return client_as(client, gid), uid


def test_so_gestor(client):  # noqa: F811
    login(client)  # dev-ana: não é gestora
    assert client.get(f"{API}/users").status_code == 403
    assert client.patch(f"{API}/users", json={"changes": [{"id": 1, "can_merge": True}]}).status_code == 403


def test_lista_busca_e_paginacao(client, gestor):  # noqa: F811
    cli, _ = gestor
    prefix = f"busca-{uuid.uuid4().hex[:6]}"
    for i in range(3):
        make_user(client, f"{prefix}-{i}")
    p1 = cli.get(f"{API}/users", params={"q": prefix, "per_page": 2}).json()
    assert p1["total"] == 3 and p1["page"] == 1 and p1["per_page"] == 2
    assert [u["github_login"] for u in p1["items"]] == [f"{prefix}-0", f"{prefix}-1"]
    p2 = cli.get(f"{API}/users", params={"q": prefix, "per_page": 2, "page": 2}).json()
    assert [u["github_login"] for u in p2["items"]] == [f"{prefix}-2"]
    assert cli.get(f"{API}/users", params={"q": "%"}).json()["total"] == 0   # % é literal, não curinga
    assert cli.get(f"{API}/users").json()["per_page"] == 8


def test_trocar_papel_aplica_os_padroes_e_registra(client, gestor):  # noqa: F811
    cli, gestor_id = gestor
    _, uid = make_user(client, f"vira-dba-{uuid.uuid4().hex[:6]}", role="viewer")
    r = cli.patch(f"{API}/users", json={"changes": [{"id": uid, "role": "dba", "can_deploy_prod": False}]})
    assert r.status_code == 200, r.text
    [u] = r.json()["items"]
    assert u["role"] == "dba" and u["can_create"] and u["can_merge"] and u["can_approve"]
    assert u["can_deploy_dev"] and u["can_deploy_stg"] and not u["can_deploy_prod"]   # o enviado vale por cima
    log = sql(client, "SELECT field, old_value, new_value, changed_by FROM user_permission_changes "
                      "WHERE user_id = %s ORDER BY field", (uid,))
    assert {(r["field"], r["old_value"], r["new_value"]) for r in log} == {
        ("role", "viewer", "dba"), ("can_create", "false", "true"), ("can_merge", "false", "true"),
        ("can_approve", "false", "true"), ("can_deploy_dev", "false", "true"), ("can_deploy_stg", "false", "true")}
    assert {r["changed_by"] for r in log} == {gestor_id}


def test_lote_e_tudo_ou_nada(client, gestor):  # noqa: F811
    cli, _ = gestor
    _, a = make_user(client, f"lote-a-{uuid.uuid4().hex[:6]}")
    _, b = make_user(client, f"lote-b-{uuid.uuid4().hex[:6]}", role="viewer")
    r = cli.patch(f"{API}/users", json={"changes": [{"id": a, "can_merge": True}, {"id": b, "can_create": True}]})
    assert r.status_code == 400 and "leitor só vê" in r.json()["detail"]
    assert sql(client, "SELECT can_merge FROM users WHERE id = %s", (a,))[0]["can_merge"] is False


@pytest.mark.parametrize("change,message", [
    ({"can_approve": True}, "só DBA pode aprovar"),
    ({"role": "dev", "can_approve": True}, "só DBA pode aprovar"),
])
def test_regras_de_permissao(client, gestor, change, message):  # noqa: F811
    cli, _ = gestor
    _, uid = make_user(client, f"regra-{uuid.uuid4().hex[:6]}")
    r = cli.patch(f"{API}/users", json={"changes": [{"id": uid, **change}]})
    assert r.status_code == 400 and message in r.json()["detail"]


def test_gestor_nao_se_tranca_para_fora(client, gestor):  # noqa: F811
    cli, me = gestor
    for change in ({"can_manage_users": False}, {"is_active": False}):
        r = cli.patch(f"{API}/users", json={"changes": [{"id": me, **change}]})
        assert r.status_code == 400
    assert cli.patch(f"{API}/users", json={"changes": [{"id": me, "can_deploy_prod": False}]}).status_code == 200


def test_erros_de_entrada(client, gestor):  # noqa: F811
    cli, _ = gestor
    _, uid = make_user(client, f"entrada-{uuid.uuid4().hex[:6]}")
    assert cli.patch(f"{API}/users", json={"changes": []}).status_code == 400
    assert cli.patch(f"{API}/users", json={"changes": [{"id": uid}, {"id": uid}]}).status_code == 400
    assert cli.patch(f"{API}/users", json={"changes": [{"id": uid, "is_bootstrap": True}]}).status_code == 400
    assert cli.patch(f"{API}/users", json={"changes": [{"id": 999999999, "can_merge": True}]}).status_code == 404


def test_criar_pede_can_create(client):  # noqa: F811
    gid, _ = make_user(client, f"sem-criar-{uuid.uuid4().hex[:6]}", role="dev", can_create=False)
    r = new_request(client_as(client, gid))
    assert r.status_code == 403 and "can_create" in r.json()["detail"]


def test_merge_pede_can_merge(client):  # noqa: F811
    gid, _ = make_user(client, f"dev-merge-{uuid.uuid4().hex[:6]}", role="dev", can_create=True, can_merge=True)
    assert client_as(client, gid).post(f"{API}/requests/999999999/merge").status_code == 404   # passou da permissão
    gid, _ = make_user(client, f"dba-sem-merge-{uuid.uuid4().hex[:6]}", role="dba", can_create=True)
    assert client_as(client, gid).post(f"{API}/requests/999999999/merge").status_code == 403


def test_deploy_por_ambiente():
    user = {"can_deploy_dev": True, "can_deploy_stg": False, "can_deploy_prod": False}
    require_deploy(user, "dev")
    for env in ("stg", "prod"):
        with pytest.raises(HTTPException) as e:
            require_deploy(user, env)
        assert e.value.status_code == 403 and f"can_deploy_{env}" in e.value.detail


def test_me_traz_as_permissoes(client):  # noqa: F811
    me = login(client).get(f"{API}/me").json()
    assert me["can_create"] is True and me["can_merge"] is False and me["can_deploy_prod"] is False
