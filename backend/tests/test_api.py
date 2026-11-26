"""Testes de integração: precisam do banco do hub com as migrations e o seed de dev aplicados.

Rodar dentro do container da API (as variáveis HUB_* vêm do compose):
    docker compose run --rm -e HUB_COOKIE_SECURE=false hub-api pytest
"""
import os
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth import COOKIE, make_session
from app.main import create_app

API = "/api/v1"
GUIDED_OK = {"operations": [{"type": "add_column", "table": "iam.member",
                             "column": {"name": "email", "data_type": "varchar(255)"}}]}


@pytest.fixture()
def client():
    assert os.environ.get("HUB_COOKIE_SECURE") == "false", "rode com HUB_COOKIE_SECURE=false"
    with TestClient(create_app()) as c:
        yield c


def login(c):
    r = c.get(f"{API}/auth/github/login", follow_redirects=False)
    assert r.status_code == 302
    assert COOKIE in r.cookies
    return c


def cookie_for(c, github_id):
    """Sessão de outro usuário do seed, assinada com o mesmo segredo."""
    s = c.app.state.settings
    with c.app.state.pool.connection() as conn:
        uid = conn.execute("SELECT id FROM users WHERE github_id = %s", (github_id,)).fetchone()["id"]
    return {COOKIE: make_session(s.session_secret, uid, 1)}


def new_request(c, **overrides):
    body = {"title": f"Adicionar email {uuid.uuid4().hex[:6]}", "mode": "guided", "scope": "core",
            "input": GUIDED_OK, **overrides}
    return c.post(f"{API}/requests", json=body)


def test_sem_sessao_401(client):
    r = client.get(f"{API}/me")
    assert r.status_code == 401
    assert r.headers["content-type"].startswith("application/problem+json")


def test_login_e_me(client):
    me = login(client).get(f"{API}/me").json()
    assert me["github_login"] == "dev-ana"
    assert me["role"] == "dev"


def test_criar_guiado_ok(client):
    r = new_request(login(client))
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "generating"
    assert body["generation_error"] is None
    f = body["generated_file"]
    assert f["file_path"].startswith(f"changelogs/core/r{body['id']}_adicionar-email-")
    assert f"id: r{body['id']}-adicionar-email-" in f["content"]
    assert body["migrations"] == []


def test_json_mal_formado_400(client):
    r = new_request(login(client), mode="sql")  # input guiado com mode sql
    assert r.status_code == 400
    assert r.json()["errors"]


def test_falha_de_geracao_e_correcao(client):
    login(client)
    bad = {"operations": [{"type": "add_column", "table": "Member", "column": {"name": "email", "data_type": "varchar(255)"}}]}
    r = new_request(client, input=bad)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "generation_failed"
    assert "tabela 'Member' inválida" in body["generation_error"]
    assert body["generated_file"] is None

    r = client.patch(f"{API}/requests/{body['id']}", json={"input": GUIDED_OK})
    assert r.status_code == 200
    fixed = r.json()
    assert fixed["status"] == "generating"
    assert fixed["generation_error"] is None
    assert fixed["generated_file"]["file_path"].endswith(".yaml")

    r = client.patch(f"{API}/requests/{body['id']}", json={"title": "outro"})
    assert r.status_code == 409


def test_correcao_por_outro_usuario_403(client):
    login(client)
    bad = {"sql": "SELECT 1;", "rollback_sql": "   "}
    body = new_request(client, mode="sql", input=bad).json()
    assert body["status"] == "generation_failed"
    r = client.patch(f"{API}/requests/{body['id']}", json={"title": "x"}, cookies=cookie_for(client, 1002))
    assert r.status_code == 403


def test_lista_filtros_e_cursor(client):
    login(client)
    ids = [new_request(client, scope="client:clientea").json()["id"] for _ in range(3)]
    page1 = client.get(f"{API}/requests", params={"mine": True, "scope": "client:clientea", "limit": 2}).json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"]
    page2 = client.get(f"{API}/requests", params={"mine": True, "scope": "client:clientea", "limit": 2,
                                                  "cursor": page1["next_cursor"]}).json()
    seen = [i["id"] for i in page1["items"] + page2["items"]]
    assert seen == sorted(seen, reverse=True)
    assert seen[:3] == sorted(ids, reverse=True)  # os 3 mais novos vêm primeiro, sem repetir


def test_logout(client):
    login(client)
    assert client.post(f"{API}/auth/logout").status_code == 204
    client.cookies.clear()
    assert client.get(f"{API}/me").status_code == 401
