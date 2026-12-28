#!/usr/bin/env bash
# Prova o agente dos ambientes locais com Docker de verdade: cria um container a partir da v0 e das versões, falha numa
# versão, continua de onde parou, atualiza, para, inicia, cancela e apaga.
# Só mexe no que cria: o agente e os containers do escopo e2elocal<pid>.
# Uso (com a stack de pé):  scripts/check-local-agent.sh -p <projeto> [args extras do docker compose]
set -euo pipefail
cd "$(dirname "$0")/.."
C=(docker compose "$@")
scope="e2elocal$$"
image="hub-agente:$scope"
work=$(mktemp -d)
cleanup() {
  docker rm -f "hub-agente-$scope" >/dev/null 2>&1 || true
  docker ps -aq --filter "name=^hub-local-$scope" | xargs -r docker rm -f >/dev/null 2>&1 || true
  docker volume ls -q --filter "name=hub-local-$scope" | xargs -r docker volume rm >/dev/null 2>&1 || true
  docker rmi "$image" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

docker build -q -t "$image" agent >/dev/null
docker run --rm -w /agent "$image" python3 -m unittest discover -s /agent

cat > "$work/seed.py" <<'PY'
import os, psycopg
from psycopg.rows import dict_row
from app import baselines
from app.db import CONN_OPTIONS
from app.git import make_provider
scope, git = os.environ["SCOPE"], make_provider()
git.ensure_repo()
with psycopg.connect(os.environ["HUB_DATABASE_URL"], row_factory=dict_row, options=CONN_OPTIONS) as c:
    if os.environ["NEW"] == "1":
        baselines.register(c, git, scope=scope + "b", content="CREATE SCHEMA iam; CREATE TABLE iam.member (id bigint PRIMARY KEY);")
        baselines.register(c, git, scope=scope, content="CREATE SCHEMA iam; CREATE TABLE iam.member (id bigint PRIMARY KEY);")
    uid = c.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    # a segunda depende de uma tabela que não existe: é a falha do teste
    stmts = {1: "CREATE TABLE iam.um (id int);", 2: "ALTER TABLE iam.falta ADD x int;", 3: "CREATE TABLE iam.tres (id int);"}
    adopt = os.environ.get("ADOPT_SQL")                # a mudança feita na mão, virando versão do escopo b
    if adopt:
        scope, stmts = scope + "b", {1: adopt, 2: "CREATE TABLE iam.depois (id int);"}
    for n in ((1, 2) if adopt or os.environ["NEW"] == "1" else (3,)):
        stmt = stmts[n]
        path = f"changelogs/{scope}/v{n}.sql"
        sha = git.commit_main(file_path=path, content=f"--liquibase formatted sql\n--changeset hub:{scope}-{n} labels:{scope}\n{stmt}\n",
                              message="teste", author_name="t", author_email="t@example.com")
        rid = c.execute("INSERT INTO requests (requester_id, title, mode, scope, input, status) "
                        "VALUES (%s, 'E2E local', 'sql', %s, '{\"sql\": \"SELECT 1;\", \"rollback_sql\": \"SELECT 1;\"}', 'merged') RETURNING id", (uid, scope)).fetchone()["id"]
        rel = c.execute("INSERT INTO releases (scope, number) VALUES (%s, %s) RETURNING id", (scope, n)).fetchone()["id"]
        c.execute("""INSERT INTO migrations (request_id, changeset_id, file_path, scope, pr_url, commit_sha, version_number,
                                             merged_at, merge_commit_sha, release_id)
                     VALUES (%s, %s, %s, %s, 'local://pr', %s, nextval('migration_version_seq'), now(), %s, %s)""",
                  (rid, f"{scope}-{n}", path, scope, sha, sha, rel))
PY
seed() { "${C[@]}" exec -T -e SCOPE="$scope" -e NEW="$1" hub-api python - < "$work/seed.py"; }
echo "== v0 e duas versões do escopo $scope"
seed 1

cat > "$work/drive.py" <<'PY'
import json, subprocess, sys, time, urllib.request, http.cookiejar
api, scope, image, network, *seed = sys.argv[1:]
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a): return None
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect)
def call(method, path, body=None):
    req = urllib.request.Request(api + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"content-type": "application/json"})
    raw = opener.open(req, timeout=20).read()
    return json.loads(raw) if raw else None
def docker(*args, ok=True):
    r = subprocess.run(["docker", *args], capture_output=True, text=True)
    if ok and r.returncode: raise SystemExit(f"docker {args}: {r.stderr}")
    return r.stdout.strip()
def wait(what, cond, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = cond()
        if got: print("ok:", what, flush=True); return got
        time.sleep(0.5)
    raise SystemExit(f"FALHOU: {what}: {json.dumps(call('GET', '/local'), ensure_ascii=False)}\n" + docker("logs", f"hub-agente-{scope}"))
def env(i): return next((e for e in call("GET", "/local")["envs"] if e["id"] == i), None)
def reach(i, status): return wait(f"{status}", lambda: (e := env(i)) and e["status"] == status and e)
def psql(name, q): return docker("exec", f"hub-local-{name}", "psql", "-U", "postgres", "-d", name, "-Atc", q)

try: opener.open(api + "/auth/github/login")
except urllib.error.HTTPError as e: assert e.code == 302, e
key = call("POST", "/local/key")["key"]
docker("run", "-d", "--name", f"hub-agente-{scope}", "--network", network, "-v", "/var/run/docker.sock:/var/run/docker.sock",
       "-e", "HUB_URL=http://hub-api:8000", "-e", f"HUB_TOKEN={key}", image)
wait("agente conectado", lambda: call("GET", "/local")["agent"]["connected"])

e = call("POST", "/local/envs", {"scope": scope}); i, name = e["id"], e["name"]
e = reach(i, "failed")
assert "iam.falta" in e["error"] and e["version"] == "0.1" and e["target_version"] == "0.2", e
assert [s["status"] for s in e["steps"]] == ["passed", "passed", "failed", "pending"], e
assert call("GET", f"/local/envs/{i}/log")["log"]
assert psql(name, "SELECT to_regclass('iam.um')") == "iam.um"
psql(name, "CREATE TABLE iam.falta (id int)")
call("POST", f"/local/envs/{i}/retry")
e = reach(i, "running")
assert e["version"] == "0.2" and e["error"] is None, e
assert psql(name, "SELECT count(*) FROM public.databasechangelog") == "2"
assert docker("port", f"hub-local-{name}", "5432") == f"127.0.0.1:{e['port']}"
subprocess.run(seed, stdin=open(__file__.replace("drive.py", "seed.py")), check=True)
c = call("GET", f"/local/envs/{i}/versions")
assert [v["label"] for v in c["applied"]] == [f"{scope} 1", f"{scope} 2"] and [v["label"] for v in c["missing"]] == [f"{scope} 3"], c
assert call("POST", f"/local/envs/{i}/update")["status"] == "updating"
wait("atualizado", lambda: (e := env(i)) and e["status"] == "running" and e["behind"] == 0 and e["version"] == "0.3")
assert psql(name, "SELECT to_regclass('iam.tres')") == "iam.tres" and psql(name, "SELECT to_regclass('iam.falta')") == "iam.falta"
def check():
    call("POST", f"/local/envs/{i}/check")
    wait("comparado", lambda: env(i)["status"] == "running")
    assert env(i)["error"] is None, env(i)["error"]
    return call("GET", f"/local/envs/{i}/versions")["changes"]
# a iam.falta foi feita na mão, e a versão 2 depende dela: não dá para montar o esperado
call("POST", f"/local/envs/{i}/check"); wait("comparação que falha", lambda: "montar o esperado" in (env(i)["error"] or "") and env(i)["status"] == "running")
call("POST", f"/local/envs/{i}/stop"); reach(i, "stopped")
call("POST", f"/local/envs/{i}/start"); e2 = reach(i, "running")
assert e2["port"] == e["port"] and psql(name, "SELECT to_regclass('iam.falta')") == "iam.falta"
docker("stop", "-t", "2", f"hub-local-{name}"); reach(i, "stopped")            # parado por fora do hub

c = call("POST", "/local/envs", {"scope": scope})
other = wait("outro container", lambda: (x := env(c["id"])) and x["port"] and x)
assert other["port"] != e["port"], "pegou a porta do container parado"
call("DELETE", f"/local/envs/{c['id']}"); wait("criação cancelada", lambda: env(c["id"]) is None)
call("DELETE", f"/local/envs/{i}"); wait("apagado", lambda: env(i) is None)
assert not docker("ps", "-aq", "--filter", f"name=^hub-local-{scope}-"), "sobrou container"
assert not docker("volume", "ls", "-q", "--filter", f"name=hub-local-{scope}-"), "sobrou volume"

# o que executa os arquivos do hub não alcança o Docker nem a chave
probe = ("import subprocess,sys; r=subprocess.run(['sh','-c','cat /proc/1/environ || curl -s --unix-socket /var/run/docker.sock "
         "http://x/version'],user='liquibase',group='liquibase',extra_groups=[],capture_output=True,text=True); sys.exit(bool(r.stdout))")
docker("exec", f"hub-agente-{scope}", "python3", "-c", probe)

# noutro escopo, sem a versão quebrada: comparar e recriar
i = call("POST", "/local/envs", {"scope": scope + "b"})["id"]; e = reach(i, "running"); name = e["name"]
c = check(); assert c["objects"] == [] and c["sql"] == "", c
psql(name, "ALTER TABLE iam.member ADD apelido text; CREATE INDEX ix_apelido ON iam.member (apelido)")
c = check(); assert c["objects"] == ["iam.member"] and "apelido" in c["sql"] and "ix_apelido" in c["sql"] and not c["unsupported"], c
psql(name, "CREATE DATABASE prova TEMPLATE hub_esperado")                        # o SQL gerado roda, ida e volta
for sql in (c["sql"], c["rollback_sql"]): docker("exec", f"hub-local-{name}", "psql", "-U", "postgres", "-d", "prova", "-v", "ON_ERROR_STOP=1", "-c", sql)

# a mudança feita na mão vira versão: o container onde ela nasceu atualiza sem perder os dados, e segue nas próximas
psql(name, "INSERT INTO iam.member (id, apelido) VALUES (1, 'fica'); ALTER TABLE iam.member ADD outra int")
at = seed.index("-T") + 1
subprocess.run(seed[:at] + ["-e", "ADOPT_SQL=" + c["sql"]] + seed[at:], stdin=open(__file__.replace("drive.py", "seed.py")), check=True)
call("POST", f"/local/envs/{i}/update")
e2 = wait("versão que já estava no banco", lambda: (x := env(i))["status"] == "running" and x)
assert e2["error"] is None and e2["version"] == "0.2" and "b 1 já estava" in e2["note"], e2
assert psql(name, "SELECT apelido FROM iam.member") == "fica" and psql(name, "SELECT to_regclass('iam.depois')") == "iam.depois"
assert psql(name, "SELECT count(*) FROM pg_database WHERE datname = 'hub_prova'") == "0"
c = check(); assert "outra" in c["sql"] and "apelido" not in c["sql"], c          # sobra só o que ainda está fora de versão
call("POST", f"/local/envs/{i}/recreate"); e2 = reach(i, "running")
assert e2["port"] == e["port"] and psql(name, "SELECT count(*) FROM information_schema.columns WHERE column_name IN ('apelido', 'outra')") == "1"
call("DELETE", f"/local/envs/{i}"); wait("apagado", lambda: env(i) is None)
print("agente local: tudo certo")
PY
port=$("${C[@]}" port hub-api 8000)
network=$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' "$("${C[@]}" ps -q hub-api)" | tr ' ' '\n' | grep '_default$')
python3 -I "$work/drive.py" "http://$port/api/v1" "$scope" "$image" "$network" \
  "${C[@]}" exec -T -e SCOPE="$scope" -e NEW=0 hub-api python -
