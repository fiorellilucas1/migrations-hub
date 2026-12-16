"""Provider local: repositório Git bare num diretório (num volume Docker, no compose).

Serve para desenvolver e testar sem GitHub. O "PR" é a própria branch: `pr_url` = `local:<branch>`.
Usa o comando `git`, sempre com configuração isolada (sem ~/.gitconfig nem config do sistema).
"""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from .base import GitError, GitProvider, PublishResult

BOT_NAME = "hub[bot]"
BOT_EMAIL = "hub-bot@hub.local"


class LocalGitProvider(GitProvider):
    def __init__(self, repo_path: str | os.PathLike):
        self.repo = Path(repo_path)

    def _env(self, cwd: Path | None) -> dict[str, str]:
        return {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(cwd or self.repo),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_COMMITTER_NAME": BOT_NAME,
            "GIT_COMMITTER_EMAIL": BOT_EMAIL,
        }

    def _git(self, *args: str, cwd: Path | None = None) -> str:
        try:
            r = subprocess.run(["git", *args], cwd=cwd, env=self._env(cwd), capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired as e:
            raise GitError(f"git {args[0]}: passou de 60 s") from e
        if r.returncode != 0:
            raise GitError(f"git {' '.join(args)}: {r.stderr.strip() or r.stdout.strip()}")
        return r.stdout.strip()

    def _push_main(self, work: Path) -> None:
        self._git("push", "--quiet", "origin", "main", cwd=work)

    def ensure_repo(self) -> None:
        """Cria o repositório bare com um primeiro commit na `main`, se ainda não existe."""
        if (self.repo / "HEAD").exists():
            return
        self.repo.mkdir(parents=True, exist_ok=True)
        self._git("init", "--quiet", "--bare", "--initial-branch=main", str(self.repo))
        with tempfile.TemporaryDirectory() as wd:
            w = Path(wd)
            self._git("clone", "--quiet", str(self.repo), str(w), cwd=w.parent)
            self._git("symbolic-ref", "HEAD", "refs/heads/main", cwd=w)
            (w / "README.md").write_text("# Changelogs\n\nMigrations geradas pelo hub. Não editar à mão.\n")
            self._git("add", "README.md", cwd=w)
            self._git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
                      "commit", "--quiet", "-m", "chore: repositório de changelogs", cwd=w)
            self._git("push", "--quiet", "origin", "main", cwd=w)

    def publish(self, *, branch: str, file_path: str, content: str, message: str,
                author_name: str, author_email: str, previous_path: str | None = None) -> PublishResult:
        self.ensure_repo()
        with tempfile.TemporaryDirectory() as wd:
            w = Path(wd) / "work"
            self._git("clone", "--quiet", str(self.repo), str(w), cwd=Path(wd))
            remote_branches = self._git("ls-remote", "--heads", "origin", branch, cwd=w)
            if remote_branches:
                self._git("checkout", "--quiet", branch, cwd=w)
            else:
                self._git("checkout", "--quiet", "-b", branch, "origin/main", cwd=w)

            if previous_path and previous_path != file_path and (w / previous_path).exists():
                self._git("rm", "--quiet", previous_path, cwd=w)
            target = w / file_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            self._git("add", file_path, cwd=w)

            changed = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=w, env=self._env(w)).returncode != 0
            if changed:
                self._git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
                          "commit", "--quiet", "-m", message, "--author", f"{author_name} <{author_email}>", cwd=w)
            if changed or not remote_branches:
                self._git("push", "--quiet", "origin", branch, cwd=w)
            sha = self._git("rev-parse", "HEAD", cwd=w)
        return PublishResult(commit_sha=sha, pr_url=f"local:{branch}")

    def merge(self, *, branch: str, message: str, changelog_path: str, changelog_content: str) -> str:
        self.ensure_repo()
        with tempfile.TemporaryDirectory() as wd:
            w = Path(wd) / "work"
            self._git("clone", "--quiet", "--branch", "main", str(self.repo), str(w), cwd=Path(wd))
            tip = self._git("rev-parse", f"origin/{branch}", cwd=w)
            already = subprocess.run(["git", "merge-base", "--is-ancestor", tip, "HEAD"], cwd=w,
                                     env=self._env(w)).returncode == 0
            if already:
                # Merge feito antes (ex.: o Git deu certo e a gravação no hub, não): devolve o mesmo commit.
                for line in self._git("log", "--merges", "--format=%H %P", "HEAD", cwd=w).splitlines():
                    sha, *parents = line.split()
                    if tip in parents:
                        return sha
                raise GitError(f"a branch {branch} já está na main, mas sem commit de merge do hub")
            self._git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
                      "merge", "--quiet", "--no-ff", "--no-commit", tip, cwd=w)
            target = w / changelog_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(changelog_content)
            self._git("add", changelog_path, cwd=w)
            self._git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
                      "commit", "--quiet", "-m", message, cwd=w)
            self._push_main(w)
            return self._git("rev-parse", "HEAD", cwd=w)

    def commit_main(self, *, file_path: str, content: str, message: str, author_name: str, author_email: str) -> str:
        self.ensure_repo()
        with tempfile.TemporaryDirectory() as wd:
            w = Path(wd) / "work"
            self._git("clone", "--quiet", "--branch", "main", str(self.repo), str(w), cwd=Path(wd))
            target = w / file_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
            self._git("add", file_path, cwd=w)
            if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=w, env=self._env(w)).returncode == 0:
                return self._git("log", "-1", "--format=%H", "HEAD", "--", file_path, cwd=w)
            self._git("-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}",
                      "commit", "--quiet", "-m", message, "--author", f"{author_name} <{author_email}>", cwd=w)
            self._push_main(w)
            return self._git("rev-parse", "HEAD", cwd=w)

    def read_file(self, ref: str, path: str) -> str:
        return self._git("--git-dir", str(self.repo), "show", f"{ref}:{path}", cwd=self.repo)
