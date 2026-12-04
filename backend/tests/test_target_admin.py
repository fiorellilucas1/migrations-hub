"""Cadastro dos bancos de destino pela Gestão (respostas conferidas contra o contrato). A v0 em si é tirada pelo
deployer (tests/test_deployer_integration.py)."""
import uuid

import pytest

from app import secrets
from tests.test_api import API, client, client_as, login  # noqa: F401 (fixture)
from tests.test_users import gestor, make_user, sql  # noqa: F401 (fixture)


@pytest.fixture()
def nome(client):  # noqa: F811
    name = f"cad{uuid.uuid4().hex[:6]}"
    yield name
    sql(client, "DELETE FROM target_databases WHERE client = %s", (name,))


BODY = {"environment": "dev", "host": "host.docker.internal", "port": 15100, "database": "teste",
        "username": "hub_leitura", "password": "s3nha-s3creta"}


def test_so_gestor_cadastra(client, nome):  # noqa: F811
    assert login(client).get(f"{API}/admin/target-databases").status_code == 403
    assert client_as(client, 1002).post(f"{API}/admin/target-databases", json={**BODY, "client": nome}).status_code == 403


def test_cadastro_cifra_a_senha_e_pede_a_v0(client, gestor, nome):  # noqa: F811
    g, uid = gestor
    r = g.post(f"{API}/admin/target-databases", json={**BODY, "client": nome})
    assert r.status_code == 201, r.text
    t = r.json()
    assert (t["scope"], t["baseline_status"], t["has_password"], t["from_env"]) == (f"{nome}:dev", "pending", True, False)
    assert (t["host"], t["port"], t["database"], t["username"]) == ("host.docker.internal", 15100, "teste", "hub_leitura")
    assert "password" not in t and "s3nha" not in r.text
    [row] = sql(client, "SELECT password_enc, created_by, baseline_requested_at FROM target_databases WHERE id = %s",
                (t["id"],))
    assert b"s3nha" not in bytes(row["password_enc"]) and secrets.decrypt(row["password_enc"]) == "s3nha-s3creta"
    assert row["created_by"] == uid and row["baseline_requested_at"] is not None
    assert any(x["id"] == t["id"] for x in g.get(f"{API}/admin/target-databases").json()["items"])
    # o escopo do banco e o compartilhado do ambiente aparecem
    scopes = [s["scope"] for s in g.get(f"{API}/scopes").json()["items"]]
    assert f"{nome}:dev" in scopes and "whitelabel:dev" in scopes

    assert g.post(f"{API}/admin/target-databases", json={**BODY, "client": nome}).status_code == 409   # já existe
    assert g.post(f"{API}/admin/target-databases", json={**BODY, "client": "Com Espaço"}).status_code == 400


def test_editar_trocar_senha_desativar_e_pedir_a_v0_de_novo(client, gestor, nome):  # noqa: F811
    g, _ = gestor
    t = g.post(f"{API}/admin/target-databases", json={**BODY, "client": nome}).json()
    r = g.post(f"{API}/admin/target-databases/{t['id']}/baseline")
    assert r.status_code == 409 and "já está sendo tirada" in r.json()["detail"]
    sql(client, "UPDATE target_databases SET baseline_status = 'ok', baseline_requested_at = NULL WHERE id = %s", (t["id"],))
    r = g.post(f"{API}/admin/target-databases/{t['id']}/baseline")
    assert r.status_code == 202 and r.json()["baseline_status"] == "pending"

    r = g.patch(f"{API}/admin/target-databases/{t['id']}", json={"port": 15101, "password": "outra"})
    assert r.status_code == 200 and r.json()["port"] == 15101
    [row] = sql(client, "SELECT password_enc FROM target_databases WHERE id = %s", (t["id"],))
    assert secrets.decrypt(row["password_enc"]) == "outra"
    r = g.patch(f"{API}/admin/target-databases/{t['id']}", json={"is_active": False})
    assert r.json()["is_active"] is False
    assert g.post(f"{API}/admin/target-databases/{t['id']}/baseline").status_code == 409
    assert g.patch(f"{API}/admin/target-databases/999999", json={"wave": 2}).status_code == 404


def test_banco_dos_testes_vem_das_variaveis_e_nao_e_editado(client, gestor):  # noqa: F811
    g, _ = gestor
    seed = next(t for t in g.get(f"{API}/admin/target-databases").json()["items"] if t["client"] == "clientea")
    assert seed["from_env"] is True and seed["has_password"] is False
    r = g.patch(f"{API}/admin/target-databases/{seed['id']}", json={"host": "outro"})
    assert r.status_code == 409


def test_sem_a_chave_nao_cadastra(client, gestor, nome, monkeypatch):  # noqa: F811
    monkeypatch.delenv("HUB_SECRETS_KEY", raising=False)
    g, _ = gestor
    r = g.post(f"{API}/admin/target-databases", json={**BODY, "client": nome})
    assert r.status_code == 409 and "HUB_SECRETS_KEY" in r.json()["detail"]


def test_whitelabel_e_um_cliente_com_bancos_proprios(client, gestor):  # noqa: F811
    """O whitelabel também é cliente: o banco dele é cadastrado como qualquer outro e entra nos escopos whitelabel."""
    g, _ = gestor
    try:
        r = g.post(f"{API}/admin/target-databases", json={**BODY, "client": "whitelabel", "environment": "stg"})
        assert r.status_code == 201, r.text
        assert r.json()["scope"] == "whitelabel:stg"
        scopes = [s["scope"] for s in g.get(f"{API}/scopes").json()["items"]]
        assert "whitelabel:stg" in scopes and "whitelabel" in scopes
    finally:
        sql(client, "DELETE FROM target_databases WHERE client = 'whitelabel' AND environment = 'stg'")
