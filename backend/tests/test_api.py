"""Testes de integração: precisam do banco do hub com as migrations e o seed de dev aplicados.

Rodar dentro do container da API (as variáveis HUB_* vêm do compose):
    scripts/test.sh   (na raiz do repositório)
"""
from dataclasses import replace
import os
import threading
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth import COOKIE, make_session
from app.main import create_app
from tests.contract import check

class CheckedClient(TestClient):
    """TestClient que confere toda resposta contra api/openapi.yaml."""

    def request(self, method, url, *args, **kwargs):
        r = super().request(method, url, *args, **kwargs)
        ctype = r.headers.get("content-type")
        body = r.json() if ctype and "json" in ctype and r.content else None
        check(method, r.request.url.path, r.status_code, ctype, body)
        return r

API = "/api/v1"
GUIDED_OK = {"operations": [{"type": "add_column", "table": "iam.member",
                             "column": {"name": "email", "data_type": "varchar(255)"}}]}

@pytest.fixture()
def client():
    assert os.environ.get("HUB_COOKIE_SECURE") == "false", "rode com HUB_COOKIE_SECURE=false"
    with CheckedClient(create_app()) as c:
        yield c

def login(c):
    r = c.get(f"{API}/auth/github/login", follow_redirects=False)
    assert r.status_code == 302
    assert COOKIE in r.cookies
    return c

def client_as(c, github_id):
    """Outro cliente HTTP, logado como outro usuário (sessão assinada com o mesmo segredo)."""
    s = c.app.state.settings
    with c.app.state.pool.connection() as conn:
        uid = conn.execute("SELECT id FROM users WHERE github_id = %s", (github_id,)).fetchone()["id"]
    other = CheckedClient(c.app)
    other.cookies.set(COOKIE, make_session(s.session_secret, uid, 1))
    return other

def new_request(c, **overrides):
    body = {"title": f"Adicionar email {uuid.uuid4().hex[:6]}", "mode": "guided", "scope": "whitelabel",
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
    assert body["status"] == "awaiting_publish"
    assert body["generation_error"] is None
    f = body["generated_file"]
    assert f["file_path"].startswith(f"changelogs/whitelabel/r{body['id']}_adicionar-email-")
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
    assert fixed["status"] == "awaiting_publish"
    assert fixed["generation_error"] is None
    assert fixed["generated_file"]["file_path"].endswith(".yaml")

    r = client.patch(f"{API}/requests/{body['id']}", json={"title": "outro"})
    assert r.status_code == 409

def test_correcao_por_outro_usuario_403(client):
    login(client)
    bad = {"sql": "SELECT 1;", "rollback_sql": "   "}
    body = new_request(client, mode="sql", input=bad).json()
    assert body["status"] == "generation_failed"
    r = client_as(client, 1002).patch(f"{API}/requests/{body['id']}", json={"title": "x"})
    assert r.status_code == 403

def test_lista_filtros_e_cursor(client):
    login(client)
    ids = [new_request(client, scope="clientea").json()["id"] for _ in range(3)]
    page1 = client.get(f"{API}/requests", params={"mine": True, "scope": "clientea", "limit": 2}).json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"]
    page2 = client.get(f"{API}/requests", params={"mine": True, "scope": "clientea", "limit": 2,
                                                  "cursor": page1["next_cursor"]}).json()
    seen = [i["id"] for i in page1["items"] + page2["items"]]
    assert seen == sorted(seen, reverse=True)
    assert seen[:3] == sorted(ids, reverse=True)  # os 3 mais novos vêm primeiro, sem repetir

def test_lista_busca_por_titulo_login_e_numero(client):
    login(client)
    mark = uuid.uuid4().hex[:8]
    rid = new_request(client, title=f"Busca {mark} 100%_x").json()["id"]
    new_request(client, title=f"Outra {mark}")
    find = lambda q: [i["id"] for i in client.get(f"{API}/requests", params={"q": q, "limit": 100}).json()["items"]]
    assert find(f"busca {mark.upper()}") == [rid]
    assert find(f"{mark} 100%_X") == [rid]
    assert find(f"{mark} 1__%") == []          # % e _ são texto, não curinga
    assert rid in find(f"#{rid}") and rid in find(str(rid))
    assert rid in find("dev-ana")

def test_logout(client):
    login(client)
    assert client.post(f"{API}/auth/logout").status_code == 204
    client.cookies.clear()
    assert client.get(f"{API}/me").status_code == 401

BAD_GUIDED = {"operations": [{"type": "add_column", "table": "Member",
                              "column": {"name": "email", "data_type": "varchar(255)"}}]}

def user_id(c, github_id):
    with c.app.state.pool.connection() as conn:
        return conn.execute("SELECT id FROM users WHERE github_id = %s", (github_id,)).fetchone()["id"]

def test_detalhe_404(client):
    assert login(client).get(f"{API}/requests/999999999").status_code == 404

def test_detalhe_com_migrations_checks_e_decisoes(client):
    req = new_request(login(client)).json()
    dba = user_id(client, 1002)
    with client.app.state.pool.connection() as conn:
        m1, m2 = (conn.execute(
            """INSERT INTO migrations (request_id, changeset_id, file_path, scope, commit_sha)
               VALUES (%s, 'cs', 'f.yaml', 'whitelabel', %s) RETURNING id""", (req["id"], sha)).fetchone()["id"]
            for sha in ("a" * 40, "b" * 40))
        cr1 = conn.execute("INSERT INTO check_runs (migration_id, status) VALUES (%s, 'failed') RETURNING id",
                           (m1,)).fetchone()["id"]
        conn.execute("INSERT INTO check_runs (migration_id, status) VALUES (%s, 'succeeded')", (m2,))
        conn.execute("""INSERT INTO decisions (migration_id, decision, origin, check_run_id, reason)
                        VALUES (%s, 'rejected', 'automatic', %s, 'lint falhou')""", (m1, cr1))
        conn.execute("""INSERT INTO decisions (migration_id, decision, origin, user_id, reason)
                        VALUES (%s, 'approved', 'dba', %s, 'ok')""", (m2, dba))
    body = client.get(f"{API}/requests/{req['id']}").json()
    ms = body["migrations"]
    assert [m["id"] for m in ms] == [m2, m1]                      # mais nova primeiro
    assert [m["is_latest_commit"] for m in ms] == [True, False]
    assert ms[0]["decisions"][0]["user"]["github_login"] == "dba-bia"
    assert ms[1]["decisions"][0]["user"] is None
    assert ms[1]["decisions"][0]["check_run_id"] == cr1
    assert [c["status"] for c in ms[1]["check_runs"]] == ["failed"]

def test_filtros_status_e_requester(client):
    login(client)
    new_request(client, input=BAD_GUIDED)
    new_request(client)
    failed = client.get(f"{API}/requests", params={"mine": True, "status": "generation_failed"}).json()["items"]
    assert failed and all(i["status"] == "generation_failed" for i in failed)
    dba = user_id(client, 1002)
    other = client.get(f"{API}/requests", params={"requester_id": dba}).json()["items"]
    assert all(i["requester"]["id"] == dba for i in other)

def test_cursor_e_limit_invalidos_400(client):
    login(client)
    assert client.get(f"{API}/requests", params={"cursor": "nao-e-cursor"}).status_code == 400
    assert client.get(f"{API}/requests", params={"limit": 0}).status_code == 400
    assert client.get(f"{API}/requests", params={"limit": 101}).status_code == 400

def test_patch_input_de_outro_modo_400(client):
    body = new_request(login(client), input=BAD_GUIDED).json()
    r = client.patch(f"{API}/requests/{body['id']}", json={"input": {"sql": "SELECT 1;", "rollback_sql": "SELECT 1;"}})
    assert r.status_code == 400

def test_patch_troca_scope_muda_a_pasta(client):
    body = new_request(login(client), input=BAD_GUIDED).json()
    r = client.patch(f"{API}/requests/{body['id']}", json={"scope": "clientea", "input": GUIDED_OK}).json()
    assert r["scope"] == "clientea"
    assert r["generated_file"]["file_path"].startswith("changelogs/clientea/")

def test_default_com_injecao_vira_generation_failed(client):
    bad = {"operations": [{"type": "add_column", "table": "iam.member",
                           "column": {"name": "x", "data_type": "text", "default": "now()); DROP TABLE iam.member; --"}}]}
    body = new_request(login(client), input=bad).json()
    assert body["status"] == "generation_failed"
    assert "não aceito" in body["generation_error"]

def test_usuario_inativo_403(client):
    gid = int(uuid.uuid4().int % 10**9) + 10**9
    with client.app.state.pool.connection() as conn:
        conn.execute("INSERT INTO users (github_id, github_login, role, is_active) VALUES (%s, 'inativo', 'dev', false)",
                     (gid,))
    assert client_as(client, gid).get(f"{API}/me").status_code == 403

def test_patch_concorrente_espera_o_lock(client):
    body = new_request(login(client), input=BAD_GUIDED).json()
    pool = client.app.state.pool
    holder = pool.getconn()
    holder.execute("SELECT 1 FROM requests WHERE id = %s FOR UPDATE", (body["id"],))
    result = {}
    t = threading.Thread(target=lambda: result.update(
        r=client.patch(f"{API}/requests/{body['id']}", json={"input": GUIDED_OK})))
    t.start()
    time.sleep(0.7)
    assert t.is_alive()          # o PATCH está esperando o lock
    holder.rollback()
    pool.putconn(holder)
    t.join(10)
    assert result["r"].status_code == 200
    # o segundo PATCH já encontra a requisição corrigida
    assert client.patch(f"{API}/requests/{body['id']}", json={"input": GUIDED_OK}).status_code == 409

def test_titulo_sem_letras_ou_numeros_400(client):
    c = login(client)
    for title in [".", "???", " - "]:
        r = new_request(c, title=title)
        assert r.status_code == 400, title
        assert "letras ou números" in str(r.json())
    ok = new_request(c, title="Índice")              # acento conta como letra
    assert ok.status_code == 201
    assert c.patch(f"{API}/requests/{ok.json()['id']}", json={"title": "..."}).status_code == 400

def test_login_dev_com_github_id(client):
    r = client.get(f"{API}/auth/github/login?github_id=1002", follow_redirects=False)
    assert r.status_code == 302
    assert client.get(f"{API}/me").json()["github_login"] == "dba-bia"
    assert client.get(f"{API}/auth/github/login?github_id=999999", follow_redirects=False).status_code == 403

def test_dev_users(client):
    users = client.get(f"{API}/auth/dev-users").json()["items"]
    assert {"dev-ana", "dba-bia"} <= {u["github_login"] for u in users}

def test_fora_do_modo_dev_nao_tem_login_por_github_id(client):
    s = client.app.state.settings
    client.app.state.settings = replace(s, auth_mode="github", github_client_id="cid", github_org="org-x",
                                        github_redirect_uri="http://hub.test/api/v1/auth/github/callback")
    try:
        # O github_id é ignorado: vai para o GitHub, sem sessão.
        r = client.get(f"{API}/auth/github/login?github_id=1002", follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"].startswith("https://github.com/login/oauth/authorize")
        assert "hub_session" not in r.cookies
        assert client.get(f"{API}/me").status_code == 401
        assert client.get(f"{API}/auth/dev-users").status_code == 404
    finally:
        client.app.state.settings = s

def test_conexao_faz_commit_antes_da_resposta():
    """get_conn precisa de scope="function": no escopo padrão o commit sai depois da resposta, e o front,
    que lê logo depois de gravar (ex.: "testar agora"), via o dado antigo."""
    import pathlib
    import re
    src = pathlib.Path(__file__).resolve().parents[1] / "app"
    uses = [(f.name, m.group(0)) for f in src.rglob("*.py") for m in re.finditer(r"Depends\(get_conn[^)]*\)", f.read_text())]
    assert uses, "nenhuma rota usa get_conn?"
    assert all('scope="function"' in u for _, u in uses), [u for u in uses if 'scope="function"' not in u[1]]
