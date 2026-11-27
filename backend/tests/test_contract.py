"""Testa o próprio conferidor de contrato: ele precisa reclamar quando a resposta foge do openapi.yaml."""
import pytest

from tests.contract import ContractError, check

PROBLEM = "application/problem+json"


def test_aceita_resposta_documentada():
    check("GET", "/api/v1/me", 401, PROBLEM, {"title": "Não autenticado", "status": 401})


def test_recusa_status_nao_documentado():
    with pytest.raises(ContractError, match="não está documentado"):
        check("GET", "/api/v1/me", 500, PROBLEM, {"title": "x", "status": 500})


def test_recusa_caminho_fora_do_contrato():
    with pytest.raises(ContractError, match="caminho não está no contrato"):
        check("GET", "/api/v1/nao-existe", 200, "application/json", {})


def test_recusa_corpo_fora_do_schema():
    with pytest.raises(ContractError, match="corpo fora do contrato"):
        check("GET", "/api/v1/me", 200, "application/json", {"id": 1, "github_login": "x"})  # faltam campos


def test_recusa_content_type_errado():
    with pytest.raises(ContractError, match="content-type"):
        check("GET", "/api/v1/me", 401, "application/json", {"title": "x", "status": 401})
