from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class GitError(Exception):
    """Falha ao falar com o repositório de changelogs. O publisher tenta de novo depois."""


@dataclass(frozen=True)
class PublishResult:
    commit_sha: str
    pr_url: str


class GitProvider(ABC):
    """Publica o arquivo gerado de uma requisição no repositório de changelogs.

    Regras para qualquer implementação:
    - a branch nasce da `main` e é só da requisição;
    - o commit tem a pessoa como autora e o hub como committer;
    - se `previous_path` é diferente de `file_path`, o arquivo antigo sai da branch;
    - publicar de novo o mesmo conteúdo não cria commit: devolve o commit atual (idempotente);
    - abre o PR na primeira publicação e devolve o mesmo `pr_url` enquanto ele estiver aberto (a correção de uma
      requisição tirada da versão, com o PR já mergeado, abre outro).

    E para o merge:
    - um commit de merge do hub na `main` (nunca fast-forward), com o `changelog.yaml` no mesmo commit;
    - se a branch já está na `main`, não faz nada e devolve o commit de merge que já existe.
    """

    @abstractmethod
    def publish(self, *, branch: str, file_path: str, content: str, message: str,
                author_name: str, author_email: str, previous_path: str | None = None) -> PublishResult:
        ...

    @abstractmethod
    def commit_main(self, *, file_path: str, content: str, message: str, author_name: str, author_email: str) -> str:
        """Grava `file_path` direto na `main` (usado só pela baseline). Devolve o SHA do commit.
        Conteúdo igual ao da `main` não cria commit: devolve o commit mais recente que mexeu no arquivo."""

    @abstractmethod
    def read_file(self, ref: str, path: str) -> str:
        """Conteúdo de `path` no commit ou branch `ref`. Levanta GitError se não existir."""

    @abstractmethod
    def merge(self, *, branch: str, message: str, changelog_path: str, changelog_content: str) -> str:
        """Junta `branch` na `main` e grava `changelog_path` no mesmo commit. Devolve o SHA do merge."""
