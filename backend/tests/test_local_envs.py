"""Ambientes locais: as rotas da pessoa e as do agente (respostas conferidas contra o contrato). O agente de verdade, com
Docker, é provado em scripts/check-local-agent.sh."""
import uuid

import pytest

from tests.test_api import API, CheckedClient, client, client_as, user_id  # noqa: F401 (client é fixture)
from tests.test_deployments import applied, hub, merged, target  # noqa: F401 (hub é fixture)
from tests.test_review import sql

V0 = "CREATE SCHEMA iam;"


@pytest.fixture()
def local(hub):  # noqa: F811
    """Whitelabel e clientea com v0, e nada de ambientes locais."""
    def clean():
        for t in ("local_envs", "local_agents", "baselines"):
            sql(hub, f"DELETE FROM {t}")
    clean()
    for scope in ("whitelabel", "clientea"):
        sql(hub, """INSERT INTO baselines (scope, file_path, commit_sha, sha256, size_bytes)
                    VALUES (%s, %s, %s, %s, 1)""", (scope, f"baselines/{scope}.sql", "c" * 40, "d" * 64))
    yield hub
    clean()


class Agent:
    def __init__(self, c, person):
        self.key = person.post(f"{API}/local/key").json()["key"]
        self.http = CheckedClient(c.app, headers={"Authorization": f"Bearer {self.key}"})

    def poll(self, **body):
        r = self.http.post(f"{API}/local-agent/poll", json=body)
        assert r.status_code == 200, r.text
        return r.json()["job"]

    def post(self, job, what, **body):
        return self.http.post(f"{API}/local-agent/jobs/{job['id']}/{what}", json=body)


@pytest.fixture()
def ana(local):
    person = client_as(local, 1001)
    agent = Agent(local, person)
    agent.poll(docker_version="29.1.3", containers=[])
    return person, agent


def envs(person):
    return person.get(f"{API}/local").json()["envs"]


def create(person, scope="clientea", mirrors="latest"):
    r = person.post(f"{API}/local/envs", json={"scope": scope, "mirrors": mirrors})
    assert r.status_code == 202, r.text
    return r.json()


def created(person, agent, **kw):
    env = create(person, **kw)
    job = agent.poll()
    agent.post(job, "progress", steps=[], port=15200)
    assert agent.post(job, "result", ok=True).status_code == 204
    return env, job


def test_conectar_o_pc(local):
    ana = client_as(local, 1001)
    assert ana.get(f"{API}/local").json() == {
        "agent": {"connected": False, "last_seen_at": None, "docker_version": None}, "envs": []}
    first = Agent(local, ana)
    assert first.key.startswith("hublocal_")
    assert not ana.get(f"{API}/local").json()["agent"]["connected"]           # a chave ainda não foi usada
    first.poll(docker_version="29.1.3")
    a = ana.get(f"{API}/local").json()["agent"]
    assert a["connected"] and a["docker_version"] == "29.1.3"
    second = Agent(local, ana)                                                # gerar outra troca a chave
    assert first.http.post(f"{API}/local-agent/poll", json={}).status_code == 401
    second.poll()
    assert ana.delete(f"{API}/local/key").status_code == 204
    assert second.http.post(f"{API}/local-agent/poll", json={}).status_code == 401


def test_agente_calado_fica_desconectado_e_trava_os_pedidos(local, ana):
    person, _ = ana
    sql(local, "UPDATE local_agents SET last_seen_at = now() - interval '1 minute'")
    assert not person.get(f"{API}/local").json()["agent"]["connected"]
    r = person.post(f"{API}/local/envs", json={"scope": "clientea"})
    assert r.status_code == 409 and "desconectado" in r.json()["detail"]


def test_a_chave_so_serve_para_o_agente(local, ana):
    _, agent = ana
    assert agent.http.get(f"{API}/me").status_code == 401
    assert agent.http.get(f"{API}/local").status_code == 401
    # e a sessão, ou um token do MCP, não passa por agente
    person = client_as(local, 1001)
    token = person.post(f"{API}/me/tokens", json={"name": "mcp"}).json()["token"]
    for headers in ({}, {"Authorization": f"Bearer {token}"}):
        assert person.post(f"{API}/local-agent/poll", json={}, headers=headers).status_code == 401


def test_pessoa_desativada_perde_o_agente(local, ana):
    _, agent = ana
    sql(local, "UPDATE users SET is_active = false WHERE github_id = 1001")
    try:
        assert agent.http.post(f"{API}/local-agent/poll", json={}).status_code == 403
    finally:
        sql(local, "UPDATE users SET is_active = true WHERE github_id = 1001")


def test_como_outra_pessoa_nao_mexe_no_pc(local, ana, monkeypatch):
    from app.auth import current_user
    local.app.dependency_overrides[current_user] = lambda: {"id": user_id(local, 1001), "impersonated_by": {"id": 1}}
    try:
        person = client_as(local, 1001)
        assert person.get(f"{API}/local").status_code == 409
        assert person.post(f"{API}/local/key").status_code == 409
    finally:
        local.app.dependency_overrides.clear()


def test_opcoes_por_escopo(local, ana):
    person, _ = ana
    _, m1 = merged(local)
    merged(local, scope="clientea")
    applied(local, m1, target(local, "dev"))
    items = {i["scope"]: [v["mirrors"] for v in i["versions"]] for i in person.get(f"{API}/local/options").json()["items"]}
    assert list(items) == ["whitelabel", "clientea"]
    assert items["whitelabel"] == ["latest"] and items["clientea"] == ["latest", "dev", "prod"]


def test_versoes_do_container_por_escopo_e_ambiente(local, ana):
    person, _ = ana
    _, wl = merged(local)
    _, own = merged(local, scope="clientea")
    merged(local, scope="outro")
    applied(local, wl, target(local, "dev"))
    ids = {}
    for scope, mirrors in (("whitelabel", "latest"), ("clientea", "latest"), ("clientea", "dev")):
        env = create(person, scope, mirrors)
        ids[env["name"]] = sql(local, "SELECT migration_ids FROM local_envs WHERE id = %s", (env["id"],))[0]["migration_ids"]
    assert ids == {"whitelabel-local": [wl], "clientea-local": [wl, own], "clientea-local-dev": [wl]}
    sql(local, "UPDATE local_envs SET ready = true, applied_count = cardinality(migration_ids)")
    merged(local)
    assert {e["name"]: e["behind"] for e in envs(person)} == {"whitelabel-local": 1, "clientea-local": 1, "clientea-local-dev": 0}


def test_criar_recusa_o_que_nao_da(local, ana):
    person, _ = ana
    for body, text in (({"scope": "semv0"}, "não tem v0"), ({"scope": "clientea", "mirrors": "stg"}, "não tem banco de stg")):
        r = person.post(f"{API}/local/envs", json=body)
        assert r.status_code == 409 and text in r.json()["detail"]
    assert person.post(f"{API}/local/envs", json={"scope": "A; DROP"}).status_code == 400


def test_nomes_nao_se_repetem(local, ana):
    person, _ = ana
    assert [create(person)["name"] for _ in range(3)] == ["clientea-local", "clientea-local-2", "clientea-local-3"]


def test_criar_iniciar_parar_apagar(local, ana):
    person, agent = ana
    merged(local)
    env = create(person)
    assert env["status"] == "creating"
    job = agent.poll()
    assert (job["kind"], job["name"]) == ("create", "clientea-local")
    steps = [{"name": "postgres", "status": "passed", "detail": None}, {"name": "v0", "status": "running", "detail": "x"}]
    assert agent.post(job, "progress", steps=steps, port=15203).json() == {"canceled": False}
    [e] = envs(person)
    assert (e["status"], e["port"], e["steps"]) == ("creating", 15203, steps)
    assert agent.post(job, "result", ok=True, log="saída").status_code == 204
    [e] = envs(person)
    assert (e["status"], e["steps"], e["version"] == e["target_version"]) == ("running", [], True)
    assert person.get(f"{API}/local/envs/{env['id']}/log").json() == {"log": "saída"}

    for action, during, after in (("stop", "stopping", "stopped"), ("start", "starting", "running")):
        assert person.post(f"{API}/local/envs/{env['id']}/{action}").json()["status"] == during
        assert person.post(f"{API}/local/envs/{env['id']}/{action}").status_code == 409     # já pedido
        agent.post(agent.poll(), "result", ok=True)
        assert envs(person)[0]["status"] == after
    assert person.delete(f"{API}/local/envs/{env['id']}").json()["status"] == "removing"
    agent.post(agent.poll(), "result", ok=True)
    assert envs(person) == [] and agent.poll() is None


def test_falha_mostra_ate_onde_foi_e_continua(local, ana):
    person, agent = ana
    merged(local)
    merged(local)
    env = create(person)
    job = agent.poll()
    failed = [{"name": "versions", "status": "failed", "detail": "parou em WL 2"}]
    agent.post(job, "progress", steps=failed, port=15200, applied=1)
    agent.post(job, "result", ok=False, error="ERROR: boom", log="tudo")
    [e] = envs(person)
    assert (e["status"], e["error"], e["steps"], e["has_log"]) == ("failed", "ERROR: boom", failed, True)
    assert sql(local, "SELECT applied_count FROM local_envs")[0]["applied_count"] == 1
    assert person.post(f"{API}/local/envs/{env['id']}/start").status_code == 409
    assert person.post(f"{API}/local/envs/{env['id']}/retry").json()["status"] == "creating"
    retry = agent.poll()
    assert (retry["kind"], retry["uid"], retry["port"]) == ("create", job["uid"], 15200)


def ids(items):
    return [v["migration_id"] for v in items]


def test_detalhes_e_atualizar(local, ana):
    person, agent = ana
    _, m1 = merged(local)
    p = person.get(f"{API}/local/preview", params={"scope": "clientea"}).json()
    assert ids(p["missing"]) == [m1] and p["applied"] == [] and p["baseline_at"]
    env, _ = created(person, agent)
    url = f"{API}/local/envs/{env['id']}"
    assert person.post(f"{url}/update").status_code == 409                     # já em dia
    _, m2 = merged(local, scope="clientea")
    _, m3 = merged(local)
    c = person.get(f"{url}/versions").json()
    assert (ids(c["applied"]), ids(c["missing"])) == ([m1], [m2, m3])
    assert c["missing"][0]["title"] == "Versão de teste" and c["missing"][0]["scope"] == "clientea"

    assert person.post(f"{url}/update").json()["status"] == "updating"
    assert person.delete(url).status_code == 409                               # cancelar aqui apagaria os dados
    job = agent.poll()
    assert job["kind"] == "create"
    agent.post(job, "progress", steps=[{"name": "versions", "status": "failed"}], applied=2)
    agent.post(job, "result", ok=False, error="ERROR: boom")
    [e] = envs(person)                                                         # o banco continua usável
    assert (e["status"], e["behind"], e["error"], len(e["steps"])) == ("running", 1, "ERROR: boom", 1)
    assert ids(person.get(f"{url}/versions").json()["missing"]) == [m3]
    person.post(f"{url}/update")
    agent.post(agent.poll(), "result", ok=True)
    [e] = envs(person)
    assert (e["status"], e["behind"], e["error"], e["steps"]) == ("running", 0, None, [])


def test_atualizar_como_dev_poe_o_novo_no_fim(local, ana, monkeypatch):
    """O dev pode receber uma versão mais antiga depois: ela entra depois das que o container já tem."""
    person, agent = ana
    _, m1 = merged(local)
    _, m2 = merged(local)
    applied(local, m2, target(local, "dev"))
    env, _ = created(person, agent, mirrors="dev")
    applied(local, m1, target(local, "dev"))
    person.post(f"{API}/local/envs/{env['id']}/update")
    monkeypatch.setattr(local.app.state.git, "read_file", lambda ref, path: path)
    b = agent.http.get(f"{API}/local-agent/jobs/{agent.poll()['id']}/bundle").json()
    paths = {r["id"]: r["file_path"] for r in sql(local, "SELECT id, file_path FROM migrations")}
    assert [v["file_path"] for v in b["versions"]] == [paths[m2], paths[m1]]


DUMP = """--
-- Name: iam; Type: SCHEMA; Schema: -; Owner: -
--

CREATE SCHEMA iam;


--
-- Name: member; Type: TABLE; Schema: iam; Owner: -
--

CREATE TABLE iam.member (
    id bigint{}
);
"""


def test_mudou_na_mao(local, ana):
    person, agent = ana
    _, m1 = merged(local)
    env, _ = created(person, agent)
    merged(local)                                                              # saiu depois: não entra no esperado
    url = f"{API}/local/envs/{env['id']}"
    assert person.get(f"{url}/versions").json()["changes"] is None
    assert person.post(f"{url}/check").json()["status"] == "checking"
    job = agent.poll()
    assert job["kind"] == "check"
    local.app.state.git.read_file, original = (lambda ref, path: path), local.app.state.git.read_file
    try:
        b = agent.http.get(f"{API}/local-agent/jobs/{job['id']}/bundle").json()
    finally:
        local.app.state.git.read_file = original
    assert len(b["versions"]) == 1
    agent.post(job, "progress", steps=[{"name": "versions", "status": "running"}], applied=0)
    assert agent.post(job, "result", ok=True).status_code == 400               # sem os schemas não há o que comparar
    r = agent.post(job, "result", ok=True, photo=DUMP.format(",\n    apelido text"), expected=DUMP.format(""))
    assert r.status_code == 204, r.text
    [e] = envs(person)
    assert (e["status"], e["behind"], e["steps"]) == ("running", 1, [])        # comparar não mexe nas versões
    c = person.get(f"{url}/versions").json()["changes"]
    assert c["objects"] == ["iam.member"] and c["unsupported"] == [] and c["checked_at"]
    assert "ADD COLUMN apelido text" in c["sql"] and "DROP COLUMN apelido" in c["rollback_sql"]
    person.post(f"{url}/update")                                               # mudou de versão: comparar de novo
    assert person.get(f"{url}/versions").json()["changes"] is None


def test_versao_que_ja_estava_no_banco(local, ana):
    person, agent = ana
    merged(local)
    env = create(person)
    job = agent.poll()
    before, after = DUMP.format(""), DUMP.format(",\n    apelido text")
    for photo, already in ((after, True), (before, False)):
        assert agent.post(job, "already", photo=photo, before=before, after=after).json() == {"already": already}
    note = "WL 1 já estava no banco, então foi marcada como aplicada, sem rodar."
    agent.post(job, "progress", steps=[{"name": "versions", "status": "passed", "note": note}], applied=1)
    agent.post(job, "result", ok=True)
    assert envs(person)[0]["note"] == note
    person.post(f"{API}/local/envs/{env['id']}/stop")
    agent.post(agent.poll(), "result", ok=True)
    assert envs(person)[0]["note"] is None                                     # vale até o próximo pedido


def test_comparacao_que_falha_nao_estraga_o_container(local, ana):
    person, agent = ana
    env, _ = created(person, agent)
    person.post(f"{API}/local/envs/{env['id']}/check")
    agent.post(agent.poll(), "result", ok=False, error="não montou")
    [e] = envs(person)
    assert (e["status"], e["error"], e["steps"]) == ("running", "não montou", [])


def test_recriar_do_zero(local, ana):
    person, agent = ana
    _, m1 = merged(local)
    env, first = created(person, agent)
    _, m2 = merged(local)
    url = f"{API}/local/envs/{env['id']}"
    r = person.post(f"{url}/recreate").json()
    assert (r["status"], r["version"], r["behind"]) == ("recreating", "0.0", 2)
    assert person.delete(url).status_code == 409
    job = agent.poll()
    assert (job["kind"], job["uid"], job["port"]) == ("recreate", first["uid"], 15200)
    agent.post(job, "result", ok=False, error="ERROR: boom")
    assert envs(person)[0]["status"] == "failed"
    person.post(f"{url}/retry")
    retry = agent.poll()
    assert retry["kind"] == "create"                                           # tentar de novo não apaga outra vez
    agent.post(retry, "result", ok=True)
    assert ids(person.get(f"{url}/versions").json()["applied"]) == [m1, m2]
    agent.poll(containers=[])                                                  # sumiu do Docker: dá para recriar
    assert person.post(f"{url}/recreate").json()["status"] == "recreating"


def test_falha_ao_iniciar_nao_vira_criacao_falha(local, ana):
    person, agent = ana
    env, job = created(person, agent)
    agent.poll(containers=[{"uid": job["uid"], "state": "stopped"}])
    person.post(f"{API}/local/envs/{env['id']}/start")
    agent.post(agent.poll(), "result", ok=False, error="porta em uso")
    [e] = envs(person)
    assert (e["status"], e["error"]) == ("stopped", "porta em uso")


def test_cancelar_no_meio(local, ana):
    person, agent = ana
    env = create(person)
    job = agent.poll()
    assert person.delete(f"{API}/local/envs/{env['id']}").json()["status"] == "removing"
    assert agent.post(job, "progress", steps=[]).json() == {"canceled": True}
    assert agent.post(job, "result", ok=True).status_code == 204              # tarde demais: não muda nada
    assert envs(person)[0]["status"] == "removing"
    assert agent.poll()["kind"] == "remove"


def test_estado_visto_pelo_agente(local, ana):
    person, agent = ana
    _, job = created(person, agent)
    agent.poll(containers=[{"uid": job["uid"], "state": "stopped"}, {"uid": str(uuid.uuid4()), "state": "running"}])
    assert envs(person)[0]["status"] == "stopped"
    agent.poll(take=False)                                                     # só o sinal: não muda nada
    assert envs(person)[0]["status"] == "stopped"
    agent.poll(containers=[])
    assert envs(person)[0]["status"] == "missing"


def test_agente_que_caiu_recebe_o_mesmo_pedido(local, ana):
    person, agent = ana
    create(person)
    first = agent.poll()
    assert agent.poll(take=False) is None
    assert agent.poll()["id"] == first["id"]


def test_cada_um_so_ve_o_proprio_pc(local, ana):
    person, agent = ana
    env = create(person)
    job = agent.poll()
    bia = client_as(local, 1002)
    other = Agent(local, bia)
    assert envs(bia) == [] and other.poll() is None
    assert bia.delete(f"{API}/local/envs/{env['id']}").status_code == 404
    assert bia.get(f"{API}/local/envs/{env['id']}/log").status_code == 404
    assert bia.get(f"{API}/local/envs/{env['id']}/versions").status_code == 404
    assert other.http.get(f"{API}/local-agent/jobs/{job['id']}/bundle").status_code == 404
    assert other.post(job, "progress", steps=[]).status_code == 404
    assert other.post(job, "result", ok=True).status_code == 404
    assert other.post(job, "already", photo="", before="", after="").status_code == 404


def test_pacote_da_criacao(local, ana, monkeypatch):
    person, agent = ana
    _, wl = merged(local)
    _, own = merged(local, scope="clientea")
    monkeypatch.setattr(local.app.state.git, "read_file", lambda ref, path: f"{ref[0]}:{path}")
    create(person)
    job = agent.poll()
    b = agent.http.get(f"{API}/local-agent/jobs/{job['id']}/bundle").json()
    assert b["image"].startswith("postgres:") and b["baseline"]["sql"] == "c:baselines/clientea.sql"
    files = [r["file_path"] for r in sql(local, "SELECT file_path FROM migrations WHERE id IN (%s, %s) ORDER BY version_number", (wl, own))]
    assert [v["file_path"] for v in b["versions"]] == files
    assert b["versions"][0]["content"] == f"b:{files[0]}"
    agent.post(job, "result", ok=True)
    assert agent.http.get(f"{API}/local-agent/jobs/{job['id']}/bundle").status_code == 409


def test_pacote_sem_os_arquivos_no_repositorio_da_502(local, ana):
    person, agent = ana
    local.app.state.git.ensure_repo()
    create(person)
    job = agent.poll()
    assert agent.http.get(f"{API}/local-agent/jobs/{job['id']}/bundle").status_code == 502
