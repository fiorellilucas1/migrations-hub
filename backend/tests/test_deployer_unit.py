"""Partes do deployer que não precisam de banco: secret por variável de ambiente e limpeza do log."""
import pytest

from app.deployer import targets
from app.deployer.run import labels_for, redact


def test_env_prefix():
    assert targets.env_prefix("secret/clientea-dev") == "HUB_TARGET_CLIENTEA_DEV_"
    assert targets.env_prefix("clientea-prod") == "HUB_TARGET_CLIENTEA_PROD_"
    with pytest.raises(targets.SecretError):
        targets.env_prefix("secret/../x")


def test_resolve_cita_so_os_nomes_que_faltam(monkeypatch):
    monkeypatch.setenv("HUB_TARGET_X_DEV_HOST", "h")
    monkeypatch.setenv("HUB_TARGET_X_DEV_DATABASE", "d")
    monkeypatch.setenv("HUB_TARGET_X_DEV_USER", "u")
    with pytest.raises(targets.SecretError, match="faltam HUB_TARGET_X_DEV_PASSWORD$"):
        targets.resolve("secret/x-dev")
    monkeypatch.setenv("HUB_TARGET_X_DEV_PASSWORD", "s3cr3t-valor")
    t = targets.resolve("secret/x-dev")
    assert (t.host, t.port, t.database, t.user) == ("h", 5432, "d", "u")
    assert "s3cr3t-valor" not in repr(t)


def test_redact():
    assert redact("url ... senha=abc123 e abc123 de novo", ["abc123", ""]) == "url ... senha=*** e *** de novo"


def test_labels():
    assert labels_for("clientea") == "core or client-clientea"
