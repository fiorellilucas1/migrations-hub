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
