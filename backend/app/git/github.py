"""Provider do GitHub: o repositório de changelogs fica no GitHub, e o bare local (volume `hub-git`) é o espelho.

O checker e o deployer leem só o espelho: não precisam da chave do GitHub e não param se ele cair.

- `main`: vem do GitHub antes de cada escrita e vai primeiro para ele, depois para o espelho.
- branches das requisições: só vão do hub para o GitHub, nunca voltam. Um push de alguém na branch do PR não entra no
  merge, que junta exatamente o commit que o hub gerou e testou.

No primeiro uso com o repositório do GitHub vazio, o que está no volume (a `main` e as branches) vai para lá com os
mesmos commits. Com o volume vazio, o espelho é refeito a partir do GitHub.
"""
from __future__ import annotations

import base64
import fcntl
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import httpx

from ..github_oauth import GitHubError
from ..org_check import _gh, app_jwt
from .base import GitError, PublishResult
from .local import LocalGitProvider

PR_BODY = ("Aberto pelo hub de migrations. A revisão, a aprovação e o merge são feitos no hub: "
           "não faça merge nem push nesta branch por aqui.")


class GitHubGitProvider(LocalGitProvider):
    def __init__(self, repo_path: str | os.PathLike, *, repo: str, app_id: str, private_key: str,
                 remote_url: str | None = None):
        super().__init__(repo_path)
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
            raise RuntimeError(f"HUB_GIT_GITHUB_REPO: '{repo}' não está no formato org/repositorio")
        self.github_repo = repo
        self.app_id = app_id
        self.private_key = private_key
        self.remote = remote_url or f"https://github.com/{repo}.git"
        self._token = ""
        self._token_until = 0.0

    # --- credencial -------------------------------------------------------

    def _api(self, method: str, path: str, token: str, **kwargs: Any) -> httpx.Response:
        try:
            return _gh(method, path, token, **kwargs)
        except GitHubError as e:
            raise GitError(f"GitHub: {e}") from e

    def _installation_token(self) -> str:
        """Token da instalação do app (1 h, em memória), só para este repositório."""
        if self._token and time.time() < self._token_until:
            return self._token
        bearer = app_jwt(self.app_id, self.private_key)
        r = self._api("GET", f"/repos/{self.github_repo}/installation", bearer)
        if r.status_code != 200:
            raise GitError(f"GitHub: {r.status_code} ao procurar o app em {self.github_repo} "
                           "(o repositório existe e o app está instalado nele?)")
        r = self._api("POST", f"/app/installations/{r.json()['id']}/access_tokens", bearer, json={
            "repositories": [self.github_repo.split("/")[1]],
            "permissions": {"contents": "write", "pull_requests": "write"}})
        if r.status_code != 201:
            raise GitError(f"GitHub: {r.status_code} ao pedir o token do app (ele tem Contents e Pull requests: write, "
                           "e a org aceitou as permissões?)")
        self._token, self._token_until = r.json()["token"], time.time() + 50 * 60
        return self._token

    def _env(self, cwd: Path | None) -> dict[str, str]:
        # O token vai pelo ambiente, só para a URL do repositório: nunca na linha de comando nem em mensagem de erro.
        env = super()._env(cwd)
        if self._token:
            basic = base64.b64encode(f"x-access-token:{self._token}".encode()).decode()
            env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"http.{self.remote}.extraheader",
                    "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}
        return env

    def _remote(self, command: str, *args: str, cwd: Path | None = None) -> str:
        self._installation_token()
        return self._git(command, *args, cwd=cwd or self.repo)

    # --- espelho ----------------------------------------------------------

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """A API e o publisher escrevem no mesmo volume: uma escrita de cada vez."""
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        with open(f"{self.repo}.lock", "w") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def ensure_repo(self) -> None:
        """Deixa a `main` do espelho igual à do GitHub. Nunca força: se as duas divergem, é erro."""
        self.repo.parent.mkdir(parents=True, exist_ok=True)
        heads = self._remote("ls-remote", "--heads", self.remote, cwd=self.repo.parent)
        if not heads:
            super().ensure_repo()
            self._remote("push", "--quiet", self.remote, "main")   # primeiro, para ser a branch padrão
            self._remote("push", "--quiet", self.remote, "refs/heads/*:refs/heads/*")
            return
        if "refs/heads/main" not in (line.split("\t")[1] for line in heads.splitlines()):
            raise GitError(f"{self.github_repo} tem branches, mas não tem a main")
        refs = "refs/heads/main:refs/heads/main"
        if not (self.repo / "HEAD").exists():
            self.repo.mkdir(parents=True, exist_ok=True)
            self._git("init", "--quiet", "--bare", "--initial-branch=main", str(self.repo))
        if not self._git("for-each-ref", "refs/heads/main", cwd=self.repo):
            refs = "refs/heads/*:refs/heads/*"   # espelho novo: traz as branches também
        try:
            # Sem --quiet: com ele o git não diz por que recusou.
            self._remote("fetch", "--atomic", self.remote, refs)
        except GitError as e:
            if "non-fast-forward" in str(e):
                raise GitError(f"a main de {self.github_repo} não continua a do volume do hub: é outro repositório ou "
                               "alguém reescreveu a main. Para levar o histórico do volume, use um repositório vazio") from e
            raise

    def _push_main(self, work: Path) -> None:
        self._remote("push", "--quiet", self.remote, "main", cwd=work)
        super()._push_main(work)

    # --- escrita ----------------------------------------------------------

    def publish(self, *, branch: str, message: str, **kwargs: Any) -> PublishResult:
        with self._locked():
            result = super().publish(branch=branch, message=message, **kwargs)
            # Sempre, mesmo sem commit novo: se o GitHub falhou na tentativa anterior, a branch só está no espelho.
            self._remote("push", "--quiet", self.remote, f"refs/heads/{branch}:refs/heads/{branch}")
        return PublishResult(commit_sha=result.commit_sha, pr_url=self._pull_request(branch, message))

    def merge(self, **kwargs: Any) -> str:
        with self._locked():
            return super().merge(**kwargs)   # o GitHub marca o PR como mergeado quando o commit chega na main

    def commit_main(self, **kwargs: Any) -> str:
        with self._locked():
            return super().commit_main(**kwargs)

    def _pull_request(self, branch: str, title: str) -> str:
        """O PR aberto da branch; abre um se não há."""
        token, path = self._installation_token(), f"/repos/{self.github_repo}/pulls"
        r = self._api("GET", path, token, params={
            "head": f"{self.github_repo.split('/')[0]}:{branch}", "state": "all", "sort": "created", "direction": "desc"})
        if r.status_code != 200:
            raise GitError(f"GitHub: {r.status_code} ao procurar o PR de {branch}")
        pulls = r.json()
        for pr in pulls:
            if pr["state"] == "open":
                return pr["html_url"]
        r = self._api("POST", path, token, json={"title": title, "head": branch, "base": "main", "body": PR_BODY})
        if r.status_code == 201:
            return r.json()["html_url"]
        if r.status_code == 422 and pulls:
            return pulls[0]["html_url"]   # já mergeado e sem commit novo: não há o que abrir
        raise GitError(f"GitHub: {r.status_code} ao abrir o PR de {branch}")
