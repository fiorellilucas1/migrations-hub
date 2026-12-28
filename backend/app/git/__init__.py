"""Integração com o repositório de changelogs (branch, commit e PR)."""
from __future__ import annotations

import os

from .base import GitError, GitProvider, PublishResult

__all__ = ["GitError", "GitProvider", "PublishResult", "make_provider"]


def make_provider() -> GitProvider:
    """Escolhe o provider por HUB_GIT_PROVIDER: `local` (só o volume) ou `github` (repositório no GitHub, com o volume
    de espelho). O checker e o deployer só leem, então usam sempre o `local`, em cima do espelho."""
    path = os.environ.get("HUB_GIT_LOCAL_PATH", "/var/lib/hub-git/changelogs.git")
    kind = os.environ.get("HUB_GIT_PROVIDER", "local")
    if kind == "local":
        from .local import LocalGitProvider
        return LocalGitProvider(path)
    if kind == "github":
        from ..settings import read_private_key
        from .github import GitHubGitProvider
        names = ("HUB_GIT_GITHUB_REPO", "HUB_GITHUB_APP_ID", "HUB_GITHUB_APP_PRIVATE_KEY_FILE")
        missing = [k for k in names if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"HUB_GIT_PROVIDER=github precisa de {', '.join(missing)}")
        repo, app_id, key_file = (os.environ[k] for k in names)
        return GitHubGitProvider(path, repo=repo, app_id=app_id, private_key=read_private_key(key_file))
    raise RuntimeError(f"HUB_GIT_PROVIDER '{kind}' não existe (use 'local' ou 'github')")
