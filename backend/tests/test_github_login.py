"""Login pelo GitHub (HUB_AUTH_MODE=github), com o GitHub simulado: nenhuma chamada sai da máquina."""
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import pytest

from app import github_oauth
from app.auth import COOKIE, STATE_COOKIE
from tests.test_api import API, client  # noqa: F401 (client é fixture)

CALLBACK = "http://hub.test/api/v1/auth/github/callback"


class FakeGitHub:
    """Responde no lugar do GitHub: quem é a pessoa e se ela é membro da org."""

    def __init__(self, monkeypatch):
        self.user = {"id": 1002, "login": "dba-bia", "name": "Bia (dba)"}
        self.member = True
        self.fail = False
        self.codes = []
        monkeypatch.setattr(github_oauth, "exchange_code", self.exchange_code)
        monkeypatch.setattr(github_oauth, "get_user", lambda token: dict(self.user))
        monkeypatch.setattr(github_oauth, "is_active_member", lambda token, org: self.member and org == "org-x")

    def exchange_code(self, client_id, client_secret, code, redirect_uri):
        if self.fail:
            raise github_oauth.GitHubError("code recusado")
        assert (client_id, client_secret, redirect_uri) == ("cid", "csecret", CALLBACK)
        self.codes.append(code)
        return "token-de-mentira"


@pytest.fixture()
def gh(client, monkeypatch):  # noqa: F811
    s = client.app.state.settings
    client.app.state.settings = replace(s, auth_mode="github", github_client_id="cid", github_client_secret="csecret",
                                        github_org="org-x", github_redirect_uri=CALLBACK)
    fake = FakeGitHub(monkeypatch)
    yield client, fake
    client.app.state.settings = s
    with client.app.state.pool.connection() as conn:  # desfaz o que os testes mudam no usuário do seed
        conn.execute("UPDATE users SET github_login = 'dba-bia', name = 'Bia (dba)', is_active = true WHERE github_id = 1002")


def start(c):
    """Começa o login e devolve o state que foi para o GitHub."""
    r = c.get(f"{API}/auth/github/login", follow_redirects=False)
    assert r.status_code == 302
    url = urlparse(r.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == github_oauth.AUTHORIZE_URL
    q = parse_qs(url.query)
    assert q["client_id"] == ["cid"] and q["redirect_uri"] == [CALLBACK] and q["scope"] == ["read:org"]
    cookie = r.headers["set-cookie"]
    assert STATE_COOKIE in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert COOKIE not in r.cookies
    return q["state"][0]


def finish(c, state, code="abc"):
    r = c.get(f"{API}/auth/github/callback", params={"code": code, "state": state}, follow_redirects=False)
    assert r.status_code == 302
    return r


def test_config(gh):
    c, _ = gh
    assert c.get(f"{API}/auth/config").json() == {"mode": "github", "org": "org-x"}


def test_config_modo_dev(client):  # noqa: F811
    assert client.get(f"{API}/auth/config").json()["mode"] == "dev"


def test_login_ok(gh):
    c, fake = gh
    r = finish(c, start(c))
    assert r.headers["location"] == "/"
    assert COOKIE in r.cookies
    assert fake.codes == ["abc"]
    assert c.get(f"{API}/me").json()["github_login"] == "dba-bia"


def test_state_errado_ou_ausente(gh):
    c, fake = gh
    start(c)
    assert finish(c, "outro-state").headers["location"] == "/login?erro=state"
    c.cookies.clear()
    assert finish(c, "qualquer").headers["location"] == "/login?erro=state"   # sem o cookie do state
    r = c.get(f"{API}/auth/github/callback", follow_redirects=False)         # sem code nem state
    assert r.headers["location"] == "/login?erro=state"
    assert fake.codes == []                                                   # nem chegou a falar com o GitHub
    assert c.get(f"{API}/me").status_code == 401


def test_github_recusou(gh):
    c, fake = gh
    fake.fail = True
    assert finish(c, start(c)).headers["location"] == "/login?erro=github"


def test_fora_da_org(gh):
    c, fake = gh
    fake.member = False
    r = finish(c, start(c))
    assert r.headers["location"] == "/login?erro=fora_da_org"
    assert COOKIE not in r.cookies


def test_primeiro_login_de_membro_da_org_entra_como_leitor(gh):
    """Membro da org sem cadastro entra como leitor: vê tudo, não muda nada, e pede permissão."""
    c, fake = gh
    fake.user = {"id": 987654321, "login": "alguem-novo", "name": "Alguém Novo"}
    try:
        r = finish(c, start(c))
        assert r.headers["location"] == "/" and COOKIE in r.cookies
        me = c.get(f"{API}/me").json()
        assert (me["github_login"], me["role"], me["can_approve"], me["can_manage_users"]) == ("alguem-novo", "viewer", False, False)
        assert c.get(f"{API}/requests").status_code == 200                     # vê
        body = {"title": "x", "mode": "sql", "scope": "whitelabel:dev", "input": {"sql": "SELECT 1;", "rollback_sql": "SELECT 1;"}}
        r = c.post(f"{API}/requests", json=body)
        assert r.status_code == 403 and "só de leitura" in r.json()["detail"]   # não cria
        assert c.get(f"{API}/review-queue").status_code == 403                 # nem o que é de DBA
        finish(c, start(c))                                                     # segundo login: o mesmo usuário
        with c.app.state.pool.connection() as conn:
            assert conn.execute("SELECT count(*) AS n FROM users WHERE github_id = 987654321").fetchone()["n"] == 1
    finally:
        with c.app.state.pool.connection() as conn:
            conn.execute("DELETE FROM users WHERE github_id = 987654321")


def test_fora_da_org_nao_cria_usuario(gh):
    c, fake = gh
    fake.user, fake.member = {"id": 987654322, "login": "de-fora", "name": None}, False
    assert finish(c, start(c)).headers["location"] == "/login?erro=fora_da_org"
    with c.app.state.pool.connection() as conn:
        assert conn.execute("SELECT 1 FROM users WHERE github_id = 987654322").fetchone() is None


def test_inativo(gh):
    c, _ = gh
    with c.app.state.pool.connection() as conn:
        conn.execute("UPDATE users SET is_active = false WHERE github_id = 1002")
    assert finish(c, start(c)).headers["location"] == "/login?erro=inativo"


def test_login_renomeado_atualiza_usuario(gh):
    """O hub acha a pessoa pelo github_id (que não muda) e atualiza login e nome."""
    c, fake = gh
    fake.user = {"id": 1002, "login": "bia-nova", "name": "Bia Nova"}
    finish(c, start(c))
    me = c.get(f"{API}/me").json()
    assert (me["github_login"], me["name"]) == ("bia-nova", "Bia Nova")


def test_callback_nao_existe_no_modo_dev(client):  # noqa: F811
    assert client.get(f"{API}/auth/github/callback?code=a&state=b", follow_redirects=False).status_code == 404


# --- reconferência da org durante a sessão (app/org_check.py) ---

class FakeChecker:
    """No lugar do OrgChecker: diz se a pessoa ainda é membro, contando as consultas."""

    def __init__(self):
        self.member = True
        self.calls = 0

    def still_member(self, user):
        self.calls += 1
        return self.member

    def mark_ok(self, user_id):
        pass


def test_quem_sai_da_org_perde_a_sessao(gh):
    c, _ = gh
    checker = FakeChecker()
    c.app.state.org_checker = checker
    try:
        finish(c, start(c))
        assert c.get(f"{API}/me").status_code == 200
        checker.member = False                     # removido da org depois do login
        r = c.get(f"{API}/me")
        assert r.status_code == 403
        assert "não é mais membro da organização org-x" in r.json()["detail"]
        assert c.get(f"{API}/requests").status_code == 403
    finally:
        c.app.state.org_checker = None


def test_desativado_com_sessao_aberta_recebe_o_motivo(gh):
    c, _ = gh
    finish(c, start(c))
    with c.app.state.pool.connection() as conn:
        conn.execute("UPDATE users SET is_active = false WHERE github_id = 1002")
    r = c.get(f"{API}/me")
    assert r.status_code == 403 and r.json()["detail"] == "Seu acesso ao hub está desativado. Fale com um DBA."


# --- "entrar como" (can_impersonate) ---

def _can_impersonate(c, github_id, value):
    with c.app.state.pool.connection() as conn:
        conn.execute("UPDATE users SET can_impersonate = %s WHERE github_id = %s", (value, github_id))


def test_entrar_como_so_com_permissao(gh):
    c, _ = gh
    finish(c, start(c))                                            # Bia, sem can_impersonate
    me = c.get(f"{API}/me").json()
    assert (me["can_impersonate"], me["impersonated_by"]) == (False, None)
    assert c.get(f"{API}/auth/impersonate/users").status_code == 403
    assert c.post(f"{API}/auth/impersonate", json={"github_id": 1001}).status_code == 403
    assert c.get(f"{API}/me").json()["github_login"] == "dba-bia"


def test_entrar_como_age_com_as_permissoes_da_pessoa(gh):
    c, _ = gh
    _can_impersonate(c, 1002, True)
    try:
        finish(c, start(c))                                        # Bia (dba que aprova), com can_impersonate
        users = c.get(f"{API}/auth/impersonate/users").json()["items"]
        assert "dev-ana" in {u["github_login"] for u in users}
        assert c.post(f"{API}/auth/impersonate", json={"github_id": 1001}).status_code == 204
        me = c.get(f"{API}/me").json()
        assert (me["github_login"], me["role"], me["impersonated_by"]) == ("dev-ana", "dev", "dba-bia")
        assert me["can_impersonate"] is True                     # o seletor continua para quem está por trás
        assert c.get(f"{API}/review-queue").status_code == 403     # como Ana (dev), sem a fila do DBA
        # a pessoa de verdade continua podendo trocar de novo, e voltar
        assert c.post(f"{API}/auth/impersonate/stop").status_code == 204
        assert c.get(f"{API}/me").json()["impersonated_by"] is None
        assert c.get(f"{API}/review-queue").status_code == 200
        assert c.post(f"{API}/auth/impersonate", json={"github_id": 999999}).status_code == 404
    finally:
        _can_impersonate(c, 1002, False)


def test_cookie_de_entrar_como_nao_vale_para_outra_sessao_nem_sem_permissao(gh):
    c, _ = gh
    _can_impersonate(c, 1002, True)
    try:
        finish(c, start(c))
        c.post(f"{API}/auth/impersonate", json={"github_id": 1001})
        as_cookie = c.cookies.get("hub_as")
        _can_impersonate(c, 1002, False)                           # perdeu a permissão: volta a ser ela mesma
        assert c.get(f"{API}/me").json()["github_login"] == "dba-bia"
        _can_impersonate(c, 1002, True)
        # o cookie de outra pessoa colado na sessão da Ana não faz nada (foi assinado para a Bia)
        from tests.test_api import client_as
        ana = client_as(c, 1001)
        ana.cookies.set("hub_as", as_cookie)
        assert ana.get(f"{API}/me").json()["github_login"] == "dev-ana"
        # login novo começa como a própria pessoa
        r = finish(c, start(c))
        assert "hub_as" in r.headers.get("set-cookie", "")
    finally:
        _can_impersonate(c, 1002, False)


# --- usuário inicial (is_bootstrap): GET /auth/bootstrap enquanto ele existir ---

BOOT = f"{API}/auth/bootstrap"


def test_usuario_inicial_vem_da_migration(client):  # noqa: F811
    with client.app.state.pool.connection() as conn:
        u = conn.execute("SELECT github_login, role, can_approve, can_impersonate, can_manage_users FROM users "
                         "WHERE is_bootstrap").fetchone()
    assert dict(u) == {"github_login": "hub-inicial", "role": "dba", "can_approve": True, "can_impersonate": True,
                       "can_manage_users": True}


def test_caminho_do_usuario_inicial(gh):
    c, _ = gh
    r = c.get(BOOT, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"] == "/" and COOKIE in r.cookies
    me = c.get(f"{API}/me").json()
    assert (me["github_login"], me["role"], me["can_manage_users"]) == ("hub-inicial", "dba", True)
    assert c.get(BOOT, follow_redirects=False).headers["location"] == "/"     # pode entrar de novo


def test_usuario_inicial_nao_passa_pela_org(gh):
    """Sem conta no GitHub, ele não é membro de org nenhuma: a reconferência não se aplica a ele."""
    c, _ = gh
    checker = FakeChecker()
    checker.member = False
    c.app.state.org_checker = checker
    try:
        c.get(BOOT, follow_redirects=False)
        assert c.get(f"{API}/me").status_code == 200 and checker.calls == 0
    finally:
        c.app.state.org_checker = None


def test_sem_o_usuario_inicial_o_caminho_fecha(gh):
    c, _ = gh
    c.get(BOOT, follow_redirects=False)                                        # sessão aberta como ele
    with c.app.state.pool.connection() as conn:
        conn.execute("UPDATE users SET is_active = false WHERE is_bootstrap")
    try:
        assert c.get(f"{API}/me").status_code == 403                          # a sessão aberta cai
        c.cookies.clear()
        r = c.get(BOOT, follow_redirects=False)
        assert r.headers["location"] == "/login?erro=inicial" and COOKIE not in r.cookies
    finally:
        with c.app.state.pool.connection() as conn:
            conn.execute("UPDATE users SET is_active = true WHERE is_bootstrap")
