import time

from app.auth import make_session, read_session

SECRET = "x" * 32


def test_sessao_valida():
    assert read_session(SECRET, make_session(SECRET, 7, 1)) == 7


def test_sessao_adulterada():
    value = make_session(SECRET, 7, 1)
    uid, exp, sig = value.split(".")
    assert read_session(SECRET, f"8.{exp}.{sig}") is None          # trocou o usuário
    assert read_session(SECRET, f"{uid}.{int(exp) + 9999}.{sig}") is None  # esticou a validade
    assert read_session("y" * 32, value) is None                   # outro segredo


def test_sessao_expirada(monkeypatch):
    value = make_session(SECRET, 7, 1)
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 2 * 3600)
    assert read_session(SECRET, value) is None


def test_sessao_mal_formada():
    for value in (None, "", "abc", "1.2", "1.2.3.4", "a.b.c"):
        assert read_session(SECRET, value) is None


# Chamadas ao GitHub do login (app/github_oauth.py), com o httpx simulado.
import httpx
import pytest

from app import github_oauth


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _get(monkeypatch, status, body):
    monkeypatch.setattr(github_oauth.httpx, "get", lambda *a, **k: _Resp(status, body))


@pytest.mark.parametrize("status,body,expected", [
    (200, {"state": "active"}, True),
    (200, {"state": "pending"}, False),   # convite ainda não aceito
    (404, {}, False),                      # não é membro
    (403, {}, False),                      # o app não enxerga a org
])
def test_membro_da_org(monkeypatch, status, body, expected):
    _get(monkeypatch, status, body)
    assert github_oauth.is_active_member("t", "org-x") is expected


def test_membro_da_org_erro_do_github(monkeypatch):
    _get(monkeypatch, 500, {})
    with pytest.raises(github_oauth.GitHubError):
        github_oauth.is_active_member("t", "org-x")


def test_get_user(monkeypatch):
    _get(monkeypatch, 200, {"id": 7, "login": "ana", "name": None, "email": "x"})
    assert github_oauth.get_user("t") == {"id": 7, "login": "ana", "name": None}
    _get(monkeypatch, 401, {"message": "Bad credentials"})
    with pytest.raises(github_oauth.GitHubError):
        github_oauth.get_user("t")


def test_troca_do_code(monkeypatch):
    monkeypatch.setattr(github_oauth.httpx, "post", lambda *a, **k: _Resp(200, {"access_token": "tok"}))
    assert github_oauth.exchange_code("c", "s", "code", "r") == "tok"
    monkeypatch.setattr(github_oauth.httpx, "post", lambda *a, **k: _Resp(200, {"error": "bad_verification_code"}))
    with pytest.raises(github_oauth.GitHubError):
        github_oauth.exchange_code("c", "s", "code", "r")

    def down(*a, **k):
        raise httpx.ConnectError("sem rede")
    monkeypatch.setattr(github_oauth.httpx, "post", down)
    with pytest.raises(github_oauth.GitHubError):
        github_oauth.exchange_code("c", "s", "code", "r")


def test_url_de_autorizacao():
    url = github_oauth.authorize_url("cid", "http://h/cb", "st")
    assert url.startswith("https://github.com/login/oauth/authorize?")
    assert "client_id=cid" in url and "state=st" in url and "scope=read%3Aorg" in url and "allow_signup=false" in url


def test_cookie_entrar_como():
    from app.auth import make_as, read_as
    v = make_as(SECRET, 5, 7, 1)
    assert read_as(SECRET, v) == (5, 7)
    t, r, exp, sig = v.split(".")
    assert read_as(SECRET, f"6.{r}.{exp}.{sig}") is None          # trocou quem é simulado
    assert read_as(SECRET, f"{t}.8.{exp}.{sig}") is None          # trocou quem está por trás
    assert read_as("y" * 32, v) is None
    assert read_as(SECRET, make_session(SECRET, 5, 1)) is None     # o cookie de sessão não serve como hub_as
