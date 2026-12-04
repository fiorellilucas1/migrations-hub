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
    monkeypatch.setenv("HUB_TARGET_ALLOWED", "h")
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
    assert labels_for("clientea", "dev") == "clientea-dev or clientea or whitelabel-dev or whitelabel"
    assert labels_for("flamengo", "prod") == "flamengo-prod or flamengo or whitelabel-prod or whitelabel"
    assert labels_for("whitelabel", "stg") == "whitelabel-stg or whitelabel"


def _target_env(monkeypatch, host="target-db", port=None):
    monkeypatch.setenv("HUB_TARGET_LOCAL_DEV_HOST", host)
    if port:
        monkeypatch.setenv("HUB_TARGET_LOCAL_DEV_PORT", str(port))
    monkeypatch.setenv("HUB_TARGET_LOCAL_DEV_DATABASE", "d")
    monkeypatch.setenv("HUB_TARGET_LOCAL_DEV_USER", "u")
    monkeypatch.setenv("HUB_TARGET_LOCAL_DEV_PASSWORD", "s3cr3t-valor")


def test_trava_sem_a_variavel_bloqueia_tudo(monkeypatch):
    monkeypatch.delenv("HUB_TARGET_ALLOWED", raising=False)
    assert targets.allowed_hosts() == set()
    _target_env(monkeypatch, host="host.docker.internal", port=5434)
    with pytest.raises(targets.HostNotAllowed) as e:
        targets.resolve("secret/local-dev")
    assert "(host.docker.internal:5434) não está em HUB_TARGET_ALLOWED" in str(e.value)
    assert "s3cr3t-valor" not in str(e.value)


def test_trava_por_host_e_porta(monkeypatch):
    monkeypatch.setenv("HUB_TARGET_ALLOWED", " target-db , Host.Docker.Internal:5434,,")
    assert targets.allowed_hosts() == {("target-db", 5432), ("host.docker.internal", 5434)}
    _target_env(monkeypatch, host="host.docker.internal", port=5434)
    assert targets.resolve("secret/local-dev").port == 5434
    _target_env(monkeypatch, host="host.docker.internal", port=5432)   # mesmo host, outra porta: bloqueia
    with pytest.raises(targets.HostNotAllowed):
        targets.resolve("secret/local-dev")


def test_trava_com_lista_vazia_bloqueia_tudo(monkeypatch):
    monkeypatch.setenv("HUB_TARGET_ALLOWED", "")
    assert targets.allowed_hosts() == set()
    _target_env(monkeypatch)
    with pytest.raises(targets.HostNotAllowed):
        targets.resolve("secret/local-dev")


def test_lock_timeout_da_config(monkeypatch):
    from app.deployer.run import DeployerConfig
    monkeypatch.delenv("HUB_DEPLOY_LOCK_TIMEOUT", raising=False)
    assert DeployerConfig.from_env().lock_timeout == "10s"
    monkeypatch.setenv("HUB_DEPLOY_LOCK_TIMEOUT", "500ms")
    assert DeployerConfig.from_env().lock_timeout == "500ms"
    monkeypatch.setenv("HUB_DEPLOY_LOCK_TIMEOUT", "10s; DROP TABLE x")
    with pytest.raises(ValueError, match="HUB_DEPLOY_LOCK_TIMEOUT"):
        DeployerConfig.from_env()
