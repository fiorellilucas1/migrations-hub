"""Integração com o repositório de changelogs (branch, commit e PR)."""
from __future__ import annotations

import os

from .base import GitError, GitProvider, PublishResult

__all__ = ["GitError", "GitProvider", "PublishResult", "make_provider"]


def make_provider() -> GitProvider:
    """Escolhe o provider por HUB_GIT_PROVIDER. Só existe o `local` por enquanto; o GitHub App entra depois."""
    kind = os.environ.get("HUB_GIT_PROVIDER", "local")
    if kind == "local":
        from .local import LocalGitProvider
        return LocalGitProvider(os.environ.get("HUB_GIT_LOCAL_PATH", "/var/lib/hub-git/changelogs.git"))
    raise RuntimeError(f"HUB_GIT_PROVIDER '{kind}' não existe (use 'local')")
