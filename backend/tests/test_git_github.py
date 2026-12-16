"""Testes do provider do GitHub: um repositório bare faz o papel do GitHub, e a API (token e PRs) é falsa."""
import subprocess

import pytest

from app.git import GitError, github, make_provider
from app.git.github import GitHubGitProvider
from app.git.local import LocalGitProvider

CHANGELOG = dict(changelog_path="changelogs/changelog.yaml", changelog_content="databaseChangeLog: []\n")


def git(repo, *args):
    return subprocess.run(["git", "--git-dir", str(repo), *args], capture_output=True, text=True, check=True).stdout.strip()


class Resp:
    def __init__(self, status_code, data=None):
        self.status_code, self._data = status_code, data

    def json(self):
        return self._data


class FakeApi:
    def __init__(self):
        self.pulls, self.calls, self.refuse = [], [], None

    def __call__(self, method, path, token, **kw):
        self.calls.append((method, path, kw))
        if self.refuse and path.endswith(self.refuse[0]):
            return Resp(self.refuse[1])
        if path == "/repos/Org/changelogs/installation":
            return Resp(200, {"id": 7})
        if path == "/app/installations/7/access_tokens":
            return Resp(201, {"token": "ghs_segredo"})
        assert path == "/repos/Org/changelogs/pulls" and token == "ghs_segredo"
        if method == "GET":
            return Resp(200, [p for p in reversed(self.pulls) if f"Org:{p['head']}" == kw["params"]["head"]])
        pr = {"head": kw["json"]["head"], "state": "open", "title": kw["json"]["title"],
              "html_url": f"https://github.com/Org/changelogs/pull/{len(self.pulls) + 1}"}
        self.pulls.append(pr)
        return Resp(201, pr)


@pytest.fixture()
def api(monkeypatch):
    fake = FakeApi()
    monkeypatch.setattr(github, "_gh", fake)
    monkeypatch.setattr(github, "app_jwt", lambda *a: "jwt")
    return fake


@pytest.fixture()
def remote(tmp_path):
    path = tmp_path / "github.git"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(path)], check=True)
    return path


def make(tmp_path, remote, volume="volume"):
    return GitHubGitProvider(tmp_path / volume / "changelogs.git", repo="Org/changelogs", app_id="1",
                             private_key="k", remote_url=str(remote))


@pytest.fixture()
def provider(tmp_path, remote, api):
    return make(tmp_path, remote)


def publish(p, branch="migration/1-a", path="changelogs/whitelabel/r1_a.yaml", content="x: 1\n"):
    return p.publish(branch=branch, file_path=path, content=content, message="migration: a (requisição 1)",
                     author_name="Ana", author_email="1001+dev-ana@users.noreply.github.com")


def human_push(remote, tmp_path, branch, file="intruso.sql"):
    """Alguém com acesso ao repositório dá push direto no GitHub."""
    w = tmp_path / f"humano-{branch.replace('/', '-')}"
    subprocess.run(["git", "clone", "-q", "--branch", branch, str(remote), str(w)], check=True)
    (w / file).write_text("DROP TABLE x;\n")
    for cmd in (["add", "."], ["-c", "user.name=h", "-c", "user.email=h@h", "commit", "-qm", "por fora"], ["push", "-q"]):
        subprocess.run(["git", *cmd], cwd=w, check=True)


def test_publica_nos_dois_e_abre_um_pr_so(provider, remote, api):
    first = publish(provider)
    again = publish(provider)
    assert first == again and first.pr_url == "https://github.com/Org/changelogs/pull/1"
    second = publish(provider, content="x: 2\n")
    assert second.pr_url == first.pr_url and len(api.pulls) == 1
    assert api.pulls[0]["title"] == "migration: a (requisição 1)"
    for repo in (remote, provider.repo):
        assert git(repo, "rev-parse", "migration/1-a") == second.commit_sha


def test_token_so_do_repositorio_e_reaproveitado(provider, api):
    publish(provider)
    publish(provider, content="x: 2\n")
    tokens = [kw["json"] for _, path, kw in api.calls if path.endswith("/access_tokens")]
    assert tokens == [{"repositories": ["changelogs"], "permissions": {"contents": "write", "pull_requests": "write"}}]


def test_merge_chega_igual_no_github_e_no_espelho(provider, remote):
    pr = publish(provider)
    sha = provider.merge(branch="migration/1-a", message="m", **CHANGELOG)
    assert git(remote, "rev-parse", "main") == git(provider.repo, "rev-parse", "main") == sha
    assert pr.commit_sha in git(remote, "log", "-1", "--format=%P", sha).split()   # é o que fecha o PR no GitHub
    assert LocalGitProvider(provider.repo).read_file(sha, "changelogs/whitelabel/r1_a.yaml") == "x: 1"


def test_commit_main_nos_dois(provider, remote):
    sha = provider.commit_main(file_path="baselines/whitelabel.sql", content="x\n", message="b",
                               author_name="Ana", author_email="a@a")
    assert git(remote, "rev-parse", "main") == git(provider.repo, "rev-parse", "main") == sha


def test_repositorio_vazio_recebe_o_historico_do_volume(tmp_path, remote, api):
    local = LocalGitProvider(tmp_path / "volume" / "changelogs.git")
    publish(local)
    sha = local.merge(branch="migration/1-a", message="m", **CHANGELOG)
    pending = publish(local, branch="migration/2-b", path="changelogs/whitelabel/r2_b.yaml")
    make(tmp_path, remote).ensure_repo()
    assert git(remote, "rev-parse", "main") == sha
    assert git(remote, "rev-parse", "migration/2-b") == pending.commit_sha


def test_volume_vazio_e_refeito_do_github(tmp_path, provider, remote):
    r = publish(provider)
    other = make(tmp_path, remote, "outro")
    other.ensure_repo()
    assert git(other.repo, "rev-parse", "main") == git(remote, "rev-parse", "main")
    assert git(other.repo, "rev-parse", "migration/1-a") == r.commit_sha


def test_repositorio_de_outro_historico_e_recusado(tmp_path, provider, remote):
    publish(provider)
    other = LocalGitProvider(tmp_path / "outro" / "changelogs.git")
    other.commit_main(file_path="a", content="a", message="a", author_name="a", author_email="a@a")
    before = git(other.repo, "rev-parse", "main")
    with pytest.raises(GitError, match="repositório vazio"):
        make(tmp_path, remote, "outro").ensure_repo()
    assert git(other.repo, "rev-parse", "main") == before


def test_push_de_fora_na_branch_do_pr_nao_entra_no_merge(tmp_path, provider, remote):
    pr = publish(provider)
    human_push(remote, tmp_path, "migration/1-a")
    sha = provider.merge(branch="migration/1-a", message="m", **CHANGELOG)
    assert pr.commit_sha in git(remote, "log", "-1", "--format=%P", sha).split()
    assert "intruso.sql" not in git(remote, "ls-tree", "-r", "--name-only", "main").split()
    with pytest.raises(GitError):   # e a correção não apaga o commit da pessoa: falha à vista
        publish(provider, content="x: 2\n")


def test_commit_de_fora_na_main_nao_trava_o_hub(tmp_path, provider, remote):
    publish(provider)
    human_push(remote, tmp_path, "main", "README2.md")
    sha = provider.merge(branch="migration/1-a", message="m", **CHANGELOG)
    assert git(remote, "rev-parse", "main") == git(provider.repo, "rev-parse", "main") == sha


def test_falha_no_push_da_branch_e_refeita(provider, remote, monkeypatch):
    publish(provider, branch="migration/0-x", path="changelogs/whitelabel/r0.yaml")
    real = provider._remote

    def fail(command, *args, **kw):
        if command == "push":
            raise GitError("sem rede")
        return real(command, *args, **kw)

    monkeypatch.setattr(provider, "_remote", fail)
    with pytest.raises(GitError):
        publish(provider)
    monkeypatch.setattr(provider, "_remote", real)
    sha = publish(provider).commit_sha
    assert git(remote, "rev-parse", "migration/1-a") == sha


def test_falha_no_espelho_depois_do_github_nao_duplica_o_merge(provider, remote, monkeypatch):
    publish(provider)
    with monkeypatch.context() as m:
        m.setattr(LocalGitProvider, "_push_main", lambda self, w: (_ for _ in ()).throw(GitError("disco")))
        with pytest.raises(GitError):
            provider.merge(branch="migration/1-a", message="m", **CHANGELOG)
    sha = provider.merge(branch="migration/1-a", message="m", **CHANGELOG)
    assert git(remote, "rev-list", "--merges", "main").split() == [sha]


def test_correcao_depois_do_merge_abre_outro_pr(provider, api):
    publish(provider)
    provider.merge(branch="migration/1-a", message="m", **CHANGELOG)
    api.pulls[0]["state"] = "closed"
    assert publish(provider, content="x: 2\n").pr_url.endswith("/pull/2")


def test_sem_permissao_o_erro_diz_o_que_conferir_e_nao_mostra_o_token(provider, api):
    api.refuse = ("/access_tokens", 422)
    with pytest.raises(GitError, match="Contents e Pull requests"):
        publish(provider)
    api.refuse = ("/pulls", 403)
    with pytest.raises(GitError) as e:
        publish(provider)
    assert "ghs_" not in str(e.value)


def test_make_provider(monkeypatch, tmp_path):
    monkeypatch.setenv("HUB_GIT_PROVIDER", "github")
    for k in ("HUB_GIT_GITHUB_REPO", "HUB_GITHUB_APP_ID", "HUB_GITHUB_APP_PRIVATE_KEY_FILE"):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(RuntimeError, match="HUB_GIT_GITHUB_REPO"):
        make_provider()
    key = tmp_path / "k.pem"
    key.write_text("-----BEGIN PRIVATE KEY-----")
    monkeypatch.setenv("HUB_GIT_GITHUB_REPO", "Org/changelogs")
    monkeypatch.setenv("HUB_GITHUB_APP_ID", "1")
    monkeypatch.setenv("HUB_GITHUB_APP_PRIVATE_KEY_FILE", str(key))
    assert make_provider().remote == "https://github.com/Org/changelogs.git"
    monkeypatch.setenv("HUB_GIT_GITHUB_REPO", "https://github.com/Org/changelogs")
    with pytest.raises(RuntimeError, match="org/repositorio"):
        make_provider()
