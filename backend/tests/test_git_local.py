"""Testes do provider Git local (repositório bare numa pasta temporária)."""
import subprocess

import pytest

from app.git import GitError
from app.git.local import BOT_EMAIL, LocalGitProvider


def git(repo, *args):
    return subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture()
def provider(tmp_path):
    return LocalGitProvider(tmp_path / "changelogs.git")


def publish(p, branch="migration/1-a", path="changelogs/core/r1_a.yaml", content="x: 1\n", previous=None):
    return p.publish(branch=branch, file_path=path, content=content, message="migration: a",
                     author_name="Ana", author_email="1001+dev-ana@users.noreply.github.com", previous_path=previous)


def test_cria_repositorio_com_main(provider):
    provider.ensure_repo()
    assert git(provider.repo, "ls-tree", "--name-only", "main") == "README.md"
    provider.ensure_repo()  # de novo não faz nada
    assert git(provider.repo, "rev-list", "--count", "main") == "1"


def test_publica_branch_com_autor_e_committer(provider):
    r = publish(provider)
    assert r.pr_url == "local:migration/1-a"
    assert git(provider.repo, "rev-parse", "migration/1-a") == r.commit_sha
    assert git(provider.repo, "log", "-1", "--format=%an <%ae>|%cn <%ce>", r.commit_sha) == \
        f"Ana <1001+dev-ana@users.noreply.github.com>|hub[bot] <{BOT_EMAIL}>"
    assert git(provider.repo, "show", f"{r.commit_sha}:changelogs/core/r1_a.yaml") == "x: 1"
    # a branch sai da main, e a main não muda
    assert git(provider.repo, "rev-list", "--count", "main") == "1"
    assert git(provider.repo, "merge-base", "main", r.commit_sha) == git(provider.repo, "rev-parse", "main")


def test_mesmo_conteudo_nao_cria_commit(provider):
    first = publish(provider)
    again = publish(provider)
    assert again.commit_sha == first.commit_sha
    assert git(provider.repo, "rev-list", "--count", "migration/1-a") == "2"  # README + 1 commit


def test_correcao_cria_commit_novo_na_mesma_branch(provider):
    first = publish(provider)
    second = publish(provider, content="x: 2\n")
    assert second.commit_sha != first.commit_sha
    assert git(provider.repo, "rev-parse", f"{second.commit_sha}^") == first.commit_sha


def test_troca_de_caminho_remove_o_arquivo_antigo(provider):
    publish(provider)
    r = publish(provider, path="changelogs/client-x/r1_b.yaml", previous="changelogs/core/r1_a.yaml")
    files = git(provider.repo, "ls-tree", "-r", "--name-only", r.commit_sha).splitlines()
    assert "changelogs/client-x/r1_b.yaml" in files
    assert "changelogs/core/r1_a.yaml" not in files


def test_branches_independentes(provider):
    a = publish(provider, branch="migration/1-a", path="changelogs/core/r1_a.yaml")
    b = publish(provider, branch="migration/2-b", path="changelogs/core/r2_b.yaml")
    assert "changelogs/core/r1_a.yaml" not in git(provider.repo, "ls-tree", "-r", "--name-only", b.commit_sha)
    assert a.commit_sha != b.commit_sha


def test_erro_do_git_vira_giterror(tmp_path):
    bad = tmp_path / "nao-e-repo"
    bad.mkdir()
    (bad / "HEAD").write_text("lixo")  # parece repositório, mas não é
    with pytest.raises(GitError):
        publish(LocalGitProvider(bad))
