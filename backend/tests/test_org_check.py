"""Reconferência da org com a credencial do GitHub App (app/org_check.py), com o GitHub simulado."""
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import org_check
from app.github_oauth import GitHubError


@pytest.fixture(scope="module")
def keys():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    return pem, key.public_key()


def test_jwt_do_app(keys):
    pem, public = keys
    token = org_check.app_jwt("12345", pem, now=1_000_000)
    claims = jwt.decode(token, public, algorithms=["RS256"], options={"verify_exp": False})
    assert claims == {"iat": 1_000_000 - 60, "exp": 1_000_000 + 540, "iss": "12345"}


class _Resp:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body or {}

    def json(self):
        return self._body


class FakeGitHubApp:
    """Responde as três chamadas do app: instalação, token da instalação e membro da org."""

    def __init__(self, monkeypatch):
        self.members = {"ana"}
        self.down = False
        self.calls = []
        monkeypatch.setattr(org_check, "_gh", self.gh)
        monkeypatch.setattr(org_check, "app_jwt", lambda app_id, key: "jwt")

    def gh(self, method, path, token):
        self.calls.append((method, path))
        if self.down:
            raise GitHubError("sem rede")
        if path == "/orgs/org-x/installation":
            return _Resp(200, {"id": 9})
        if path == "/app/installations/9/access_tokens":
            return _Resp(201, {"token": "inst-token"})
        if path.startswith("/orgs/org-x/members/"):
            assert token == "inst-token"
            return _Resp(204 if path.rsplit("/", 1)[1] in self.members else 404)
        raise AssertionError(path)


@pytest.fixture()
def gh_app(monkeypatch):
    return FakeGitHubApp(monkeypatch)


def checker(minutes=5):
    return org_check.OrgChecker("1", "pem", "org-x", minutes * 60)


ANA = {"id": 1, "github_login": "ana"}


def test_membro_e_nao_membro(gh_app):
    c = checker()
    assert c.still_member(ANA) is True
    assert c.still_member({"id": 2, "github_login": "bia"}) is False


def test_so_reconfere_depois_do_intervalo(gh_app, monkeypatch):
    c = checker(minutes=5)
    now = [1_000.0]
    monkeypatch.setattr(org_check.time, "time", lambda: now[0])
    assert c.still_member(ANA)
    gh_app.members.clear()                         # saiu da org
    now[0] += 4 * 60
    assert c.still_member(ANA)                     # ainda no cache
    now[0] += 2 * 60
    assert not c.still_member(ANA)                 # passou o intervalo: cortou
    tokens = [p for _, p in gh_app.calls if p.endswith("access_tokens")]
    assert len(tokens) == 1                        # o token da instalação é reaproveitado


def test_login_marca_como_conferido(gh_app):
    c = checker()
    c.mark_ok(1)
    assert c.still_member(ANA) and gh_app.calls == []


def test_github_fora_do_ar_nao_derruba_a_sessao(gh_app, monkeypatch):
    c = checker()
    now = [1_000.0]
    monkeypatch.setattr(org_check.time, "time", lambda: now[0])
    gh_app.down = True
    assert c.still_member(ANA)                     # segue
    gh_app.down = False
    gh_app.members.clear()
    now[0] += org_check.RETRY_AFTER_ERROR + 1      # tenta de novo em 1 min, não em 5
    assert not c.still_member(ANA)


def test_app_nao_instalado_na_org(monkeypatch):
    monkeypatch.setattr(org_check, "app_jwt", lambda app_id, key: "jwt")
    monkeypatch.setattr(org_check, "_gh", lambda method, path, token: _Resp(404))
    with pytest.raises(GitHubError, match="instalado"):
        checker().is_member("ana")


def test_modo_dev_nao_reconfere():
    class S:
        auth_mode = "dev"
    assert org_check.make_checker(S()) is None
    assert org_check.still_member(object(), ANA) is True
