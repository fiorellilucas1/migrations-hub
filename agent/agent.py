"""Agente dos ambientes locais: cria e cuida dos containers Postgres deste PC, a pedido do hub.

É sempre ele que chama o hub (HUB_URL, com a chave HUB_TOKEN); nenhuma porta é aberta para fora. Sabe fazer seis
coisas: criar, recriar, iniciar, parar, apagar e comparar o banco com as versões dele. Um pedido diferente é recusado.

- Só mexe em container e volume com a label `hub.local-env`, posta por ele mesmo na criação.
- O Postgres escuta só em 127.0.0.1, na primeira porta livre a partir de 15200.
- A v0 e as versões vêm do hub e podem conter comandos (`\\!` do psql, `executeCommand` do Liquibase). Por isso o psql e o
  Liquibase rodam como o usuário `liquibase`, que não alcança o socket do Docker nem a chave.
- Todo pedido pode rodar de novo do começo: se o agente cair no meio, o hub entrega o mesmo pedido outra vez.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LABEL = "hub.local-env"
NETWORK = "hub-local"
SOCKET = "/var/run/docker.sock"
PREFIX = "hub-local-"
PORTS = range(15200, 15400)
PASSWORD = "postgres"             # só atende em 127.0.0.1, e os dados são de desenvolvimento
IMAGE = re.compile(r"^postgres:[\w.-]+$")
SAFE_NAME = re.compile(r"^[a-z0-9_-]{1,80}$")
SAFE_UID = re.compile(r"^[0-9a-f-]{36}$")
LOW_USER = "liquibase"
TRIAL = "hub_prova"               # cópia do hub_esperado com uma versão a mais, só durante a conferência
EXPECTED = "hub_esperado"         # no mesmo Postgres: a v0 mais as versões, sem nada feito na mão
POLL_SECONDS = 2
STEPS = ("postgres", "v0", "versions", "verify")


class Failure(Exception):
    """O pedido falhou por um motivo que a pessoa precisa ler."""


class Canceled(Exception):
    """A pessoa cancelou o pedido na tela."""


class HubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def say(text: str) -> None:
    print(time.strftime("%H:%M:%S"), text, flush=True)


# --- hub -------------------------------------------------------------------

class Hub:
    def __init__(self, url: str, token: str):
        self.base, self.token = url.rstrip("/") + "/api/v1/local-agent", token

    def call(self, method: str, path: str, body: dict | None = None, timeout: int = 30):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json",
                                              "User-Agent": "hub-agente"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read()).get("detail") or str(e)
            except ValueError:
                detail = str(e)
            raise HubError(e.code, str(detail)) from e
        except (OSError, http.client.HTTPException) as e:
            raise HubError(0, f"o hub não respondeu: {e}") from e
        return json.loads(raw) if raw else None

    def insist(self, method: str, path: str, body: dict | None = None, timeout: int = 30):
        """Como `call`, mas espera o hub voltar se ele estiver fora do ar."""
        wait = 1
        while True:
            try:
                return self.call(method, path, body, timeout)
            except HubError as e:
                if e.status and e.status < 500 or wait > 60:
                    raise
            time.sleep(wait)
            wait *= 2


# --- docker ----------------------------------------------------------------

class DockerError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class _Unix(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCKET)


class Docker:
    def call(self, method: str, path: str, body: dict | None = None, ok: tuple[int, ...] = (), timeout: int = 60,
             each_line=None, **query):
        conn = _Unix("localhost", timeout=timeout)
        try:
            conn.request(method, path + ("?" + urllib.parse.urlencode(query) if query else ""),
                         body=None if body is None else json.dumps(body), headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            if each_line and r.status < 300:
                for line in r:
                    each_line(json.loads(line))
                return None
            raw = r.read()
        except OSError as e:
            raise DockerError(0, f"o Docker não respondeu: {e}") from e
        finally:
            conn.close()
        data = json.loads(raw) if raw.strip().startswith((b"{", b"[")) else None
        if r.status >= 300 and r.status not in ok:
            raise DockerError(r.status, (data or {}).get("message") or f"Docker respondeu {r.status}")
        return data

    def version(self) -> str:
        return self.call("GET", "/version")["Version"]

    def mine(self) -> list[dict]:
        return self.call("GET", "/containers/json", all="true", filters=json.dumps({"label": [LABEL]}))

    def find(self, uid: str) -> dict | None:
        """O container deste ambiente, achado pela label, nunca pelo nome."""
        return next((c for c in self.mine() if c["Labels"].get(LABEL) == uid), None)

    def image(self, name: str, tick) -> None:
        if self.call("GET", f"/images/{name}/json", ok=(404,)).get("Id"):
            return
        repo, tag = name.split(":")

        def line(event: dict) -> None:
            if event.get("error"):
                raise Failure(f"Não deu para baixar a imagem {name}: {event['error']}")
            tick()
        self.call("POST", "/images/create", fromImage=repo, tag=tag, each_line=line, timeout=300)


def published_port(container: dict) -> int | None:
    """A porta pedida na criação (vale também com o container parado)."""
    bindings = container["HostConfig"]["PortBindings"].get("5432/tcp") or []
    return int(bindings[0]["HostPort"]) if bindings else None


# --- os pedidos ------------------------------------------------------------

class Job:
    def __init__(self, hub: Hub, docker: Docker, data: dict, host_network: bool):
        if data["kind"] not in ("create", "recreate", "start", "stop", "remove", "check"):
            raise Failure(f"Pedido desconhecido: {data['kind']}")
        if not SAFE_NAME.match(data["name"]) or not SAFE_UID.match(data["uid"]):
            raise Failure("Nome de container inválido.")
        self.hub, self.docker, self.host_network = hub, docker, host_network
        self.id, self.kind, self.uid, self.name = data["id"], data["kind"], data["uid"], data["name"]
        self.db = self.name
        self.dumps: dict[str, str] = {}
        self.container = PREFIX + self.name          # o mesmo nome no container e no volume
        self.steps = [{"name": n, "status": "pending", "detail": None} for n in STEPS]
        self.port: int | None = data["port"]
        self.applied: int | None = None
        self.log: list[str] = []
        self.sent = 0.0

    def run(self) -> None:
        getattr(self, self.kind)()

    # andamento

    def report(self) -> None:
        self.sent = time.monotonic()
        r = self.hub.insist("POST", f"/jobs/{self.id}/progress",
                            {"steps": self.steps, "port": self.port, "applied": self.applied})
        if r["canceled"]:
            raise Canceled()

    def tick(self) -> None:
        """No meio de um passo demorado: conta o andamento e descobre se a pessoa cancelou."""
        if time.monotonic() - self.sent > 1.5:
            self.report()

    def step(self, name: str, detail: str | None = None) -> None:
        """Fecha o passo atual e começa `name`."""
        for s in self.steps:
            if s["status"] == "running":
                s["status"] = "passed"
            if s["name"] == name:
                s.update(status="running", detail=detail)
        self.log.append(f"### {name}")
        self.report()

    def detail(self, text: str) -> None:
        for s in self.steps:
            if s["status"] == "running":
                s["detail"] = text

    def fail_step(self) -> None:
        for s in self.steps:
            if s["status"] == "running":
                s["status"] = "failed"

    # iniciar, parar, apagar

    def _existing(self) -> dict:
        c = self.docker.find(self.uid)
        if c is None:
            raise Failure("O container não está mais neste PC.")
        return c

    def start(self) -> None:
        c = self._existing()
        try:
            self.docker.call("POST", f"/containers/{c['Id']}/start", ok=(304,))
        except DockerError as e:
            if "port" in str(e):
                raise Failure(f"A porta {self.port} está em uso por outro programa. Libere e tente de novo.") from e
            raise
        self.wait_ready(c["Id"])

    def stop(self) -> None:
        self.docker.call("POST", f"/containers/{self._existing()['Id']}/stop", ok=(304,), t=20)

    def remove(self) -> None:
        c = self.docker.find(self.uid)
        if c:
            self.docker.call("DELETE", f"/containers/{c['Id']}", ok=(404,), force="true")
        vol = self.docker.call("GET", f"/volumes/{self.container}", ok=(404,))
        if (vol.get("Labels") or {}).get(LABEL) == self.uid:
            self.docker.call("DELETE", f"/volumes/{self.container}", ok=(404,))

    # comparar com as versões

    def check(self) -> None:
        """Monta ao lado um banco só com a v0 e as versões deste container (fica para a próxima vez) e tira a foto do
        schema dos dois. Quem compara é o hub, como no drift."""
        self._existing()
        bundle = self.hub.insist("GET", f"/jobs/{self.id}/bundle", timeout=300)
        try:
            self.build_expected(bundle["baseline"], bundle["versions"])
        except Failure as e:
            raise Failure(f"Não deu para montar o esperado para comparar: {e}") from e
        self.dumps = {"photo": self.dump(self.name), "expected": self.dump(EXPECTED)}

    def build_expected(self, baseline: dict, versions: list[dict]) -> None:
        self.db = EXPECTED
        try:
            self.load_baseline(baseline)
            if not all(self.done(versions)):
                code, out = self.liquibase(versions, "update", self.tick)
                self.log.append(out)
                if code:
                    raise Failure(last_error(out))
        finally:
            self.db = self.name

    def adopt(self, baseline: dict, versions: list[dict], i: int) -> bool:
        """A versão `i` falhou. Se o banco já tem tudo o que ela muda (foi feita aqui na mão e virou requisição), marca como
        aplicada, sem rodar. Na dúvida, não marca: vale o erro dela."""
        label = versions[i]["label"]
        self.detail(f"vendo se {label} já está no banco")
        self.report()
        try:
            self.build_expected(baseline, versions[:i])
            before = self.dump(EXPECTED)
            # Uma cópia só copia se ninguém estiver conectado no original.
            self.query("postgres", f"SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = '{EXPECTED}'")
            self.query("postgres", f'DROP DATABASE IF EXISTS "{TRIAL}" WITH (FORCE)')
            self.query("postgres", f'CREATE DATABASE "{TRIAL}" TEMPLATE "{EXPECTED}"')
            try:
                self.db = TRIAL
                code, out = self.liquibase(versions[:i + 1], "update", self.tick)
                if code:
                    self.log.append(f"{label} também falha num banco limpo: {last_error(out)}")
                    return False
                after = self.dump(TRIAL)
            finally:
                self.db = self.name
                self.query("postgres", f'DROP DATABASE IF EXISTS "{TRIAL}" WITH (FORCE)')
            if not self.hub.call("POST", f"/jobs/{self.id}/already",
                                 {"photo": self.dump(self.name), "before": before, "after": after}, timeout=120)["already"]:
                self.log.append(f"o banco não tem tudo o que {label} faz")
                return False
            code, out = self.liquibase(versions[:i + 1], "changelog-sync", self.tick)
        except (Failure, HubError) as e:
            self.log.append(f"não deu para conferir se {label} já estava no banco: {e}")
            return False
        self.log.append(out)
        return code == 0 and self.done(versions)[i]

    def dump(self, db: str) -> str:
        host, port = self.address
        code, out = self.low(["pg_dump", "--schema-only", "--no-owner", "--no-privileges",
                              "--exclude-table=public.databasechangelog", "--exclude-table=public.databasechangeloglock",
                              "-h", host, "-p", str(port), "-U", "postgres", "-d", db], self.tick, only_stdout=True)
        if code:
            raise Failure(f"O pg_dump falhou: {last_error(out)}")
        return out

    # criar (ou continuar de onde parou)

    def recreate(self) -> None:
        self.remove()
        self.create()

    def create(self) -> None:
        self.step("postgres")
        bundle = self.hub.insist("GET", f"/jobs/{self.id}/bundle", timeout=300)
        cid = self.ensure_container(bundle["image"])
        self.wait_ready(cid)
        self.detail(f"127.0.0.1:{self.port}")
        self.step("v0")
        self.load_baseline(bundle["baseline"])
        self.apply(bundle["baseline"], bundle["versions"])
        self.step("verify")
        missing = [v["label"] for v, done in zip(bundle["versions"], self.done(bundle["versions"])) if not done]
        if missing:
            raise Failure(f"O Liquibase terminou, mas não registrou {', '.join(missing[:5])}.")
        self.detail(f"{len(bundle['versions'])} versões registradas")
        for s in self.steps:
            s["status"] = "passed"
        self.report()

    def ensure_container(self, image: str) -> str:
        c = self.docker.find(self.uid)
        if c:
            self.port = published_port(self.docker.call("GET", f"/containers/{c['Id']}/json"))
            self.docker.call("POST", f"/containers/{c['Id']}/start", ok=(304,))
            return c["Id"]
        if not IMAGE.match(image):
            raise Failure(f"O agente só sobe a imagem oficial do Postgres, e o hub pediu {image}.")
        self.detail(f"baixando {image}")
        self.docker.image(image, self.tick)
        self.detail("")
        self.docker.call("POST", "/volumes/create", {"Name": self.container, "Labels": {LABEL: self.uid}})
        vol = self.docker.call("GET", f"/volumes/{self.container}")
        if (vol.get("Labels") or {}).get(LABEL) != self.uid:
            raise Failure(f"Já existe um volume {self.container} que não é deste ambiente. Apague ou renomeie.")
        # Um container parado não segura a porta, mas vai precisar dela quando voltar.
        taken = {published_port(self.docker.call("GET", f"/containers/{c['Id']}/json")) for c in self.docker.mine()}
        # Recriando, tenta a mesma porta: as conexões salvas continuam valendo.
        for port in ([self.port] if self.port in PORTS else []) + list(PORTS):
            if port in taken:
                continue
            cid = self.docker.call("POST", "/containers/create", self.container_config(image, port), name=self.container)["Id"]
            try:
                self.docker.call("POST", f"/containers/{cid}/start")
            except DockerError as e:
                self.docker.call("DELETE", f"/containers/{cid}", ok=(404,), force="true")
                if "port" in str(e).lower():      # ocupada: tenta a próxima
                    continue
                raise
            self.port = port
            return cid
        raise Failure(f"Nenhuma porta livre entre {PORTS.start} e {PORTS.stop - 1}.")

    def container_config(self, image: str, port: int) -> dict:
        return {
            "Image": image, "Labels": {LABEL: self.uid},
            "Env": [f"POSTGRES_PASSWORD={PASSWORD}"],
            "HostConfig": {
                "PortBindings": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(port)}]},
                "Mounts": [{"Type": "volume", "Source": self.container, "Target": "/var/lib/postgresql/data"}],
                "NetworkMode": NETWORK, "RestartPolicy": {"Name": "no"}},
        }

    # postgres

    @property
    def address(self) -> tuple[str, int]:
        """O agente na rede do host fala com a porta publicada; fora dela, com o container pela rede hub-local."""
        return ("127.0.0.1", self.port) if self.host_network else (self.container, 5432)

    def low(self, args: list[str], tick=None, only_stdout: bool = False) -> tuple[int, str]:
        """Roda psql ou Liquibase como o usuário sem privilégios, com um ambiente limpo."""
        env = {"PATH": os.environ["PATH"], "HOME": "/tmp", "LANG": "C.UTF-8", "PGPASSWORD": PASSWORD,
               "PGCONNECT_TIMEOUT": "5", "LIQUIBASE_COMMAND_USERNAME": "postgres", "LIQUIBASE_COMMAND_PASSWORD": PASSWORD,
               "LIQUIBASE_ANALYTICS_ENABLED": "false"}
        if os.environ.get("JAVA_HOME"):
            env["JAVA_HOME"] = os.environ["JAVA_HOME"]
        with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as err:
            p = subprocess.Popen(args, env=env, stdin=subprocess.DEVNULL, stdout=out, 
                                 stderr=err if only_stdout else subprocess.STDOUT, text=True,
                                 user=LOW_USER, group=LOW_USER, extra_groups=[], cwd="/tmp", start_new_session=True)
            try:
                while p.poll() is None:
                    if tick:
                        tick()
                    time.sleep(0.2)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, 9)
                    p.wait()
            shown = err if only_stdout and p.returncode else out
            shown.seek(0)
            return p.returncode, shown.read()

    def psql(self, db: str, *args: str, tick=None) -> tuple[int, str]:
        host, port = self.address
        return self.low(["psql", "-X", "-v", "ON_ERROR_STOP=1", "-q", "-At", "-h", host, "-p", str(port),
                         "-U", "postgres", "-d", db, *args], tick)

    def query(self, db: str, sql: str) -> str:
        code, out = self.psql(db, "-c", sql)
        if code:
            raise Failure(out.strip()[-1000:])
        return out.strip()

    def wait_ready(self, cid: str) -> None:
        """Pela rede: durante a primeira subida o Postgres só escuta no socket interno."""
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.psql("postgres", "-c", "SELECT 1")[0] == 0:
                return
            if not self.docker.call("GET", f"/containers/{cid}/json")["State"]["Running"]:
                raise Failure("O Postgres parou logo depois de subir. Veja `docker logs " + self.container + "`.")
            if self.kind in ("create", "recreate"):
                self.tick()
            time.sleep(0.5)
        raise Failure("O Postgres não respondeu em 90 segundos.")

    def load_baseline(self, baseline: dict) -> None:
        """A v0 entra num banco novo; o comentário no banco diz que ela entrou inteira."""
        mark = f"hub v0 {re.sub(r'[^0-9a-f]', '', baseline['sha256'])}"
        got = self.query("postgres", "SELECT coalesce(shobj_description(oid, 'pg_database'), '-') FROM pg_database "
                                     f"WHERE datname = '{self.db}'")
        if got == mark:
            return
        if got:
            self.query("postgres", f'DROP DATABASE "{self.db}" WITH (FORCE)')
        self.query("postgres", f'CREATE DATABASE "{self.db}"')
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o755)
            path = Path(tmp) / "v0.sql"
            path.write_text(baseline["sql"] + "\n", encoding="utf-8")
            path.chmod(0o644)
            code, out = self.psql(self.db, "-f", str(path), tick=self.tick)
        self.log.append(out)
        if code:
            raise Failure(f"A v0 não carregou: {last_error(out)}")
        self.query("postgres", f"COMMENT ON DATABASE \"{self.db}\" IS '{mark}'")

    def done(self, versions: list[dict]) -> list[bool]:
        """Quais versões já estão registradas no banco (pelo arquivo, como o deployer confere)."""
        if self.query(self.db, "SELECT to_regclass('public.databasechangelog') IS NOT NULL") != "t":
            return [False] * len(versions)
        files = set(self.query(self.db, "SELECT filename FROM public.databasechangelog").splitlines())
        return [v["file_path"] in files for v in versions]

    def apply(self, baseline: dict, versions: list[dict]) -> None:
        """Um `liquibase update` só: ele aplica na ordem, pula o que já entrou e para na primeira que falhar. Se ela já
        estava no banco, continua das seguintes."""
        def progress(force: bool = False) -> None:
            if not force and time.monotonic() - self.sent <= 1.5:
                return
            flags = self.done(versions)
            self.applied = flags.index(False) if False in flags else len(flags)
            current = versions[min(self.applied, len(versions) - 1)]["label"]
            self.detail(f"{current}, {min(self.applied + 1, len(versions))} de {len(versions)}")
            self.report()

        self.step("versions", None if versions else "nenhuma ainda")
        if not versions:
            self.applied = 0
            return
        adopted: list[str] = []
        while True:
            code, out = self.liquibase(versions, "update", progress)
            self.log.append(out)
            progress(force=True)
            if not code:
                break
            i = min(self.applied, len(versions) - 1)
            if not self.adopt(baseline, versions, i):
                self.detail(f"parou em {versions[i]['label']}")
                raise Failure(last_error(out))
            adopted.append(versions[i]["label"])
        self.detail(f"{len(versions)} de {len(versions)}")
        if adopted:
            what = "já estava no banco, então foi marcada" if len(adopted) == 1 else "já estavam no banco, então foram marcadas"
            next(s for s in self.steps if s["name"] == "versions")["note"] = \
                f"{', '.join(adopted)[:300]} {what} como aplicada{'s' if len(adopted) > 1 else ''}, sem rodar."

    def liquibase(self, versions: list[dict], command: str, tick) -> tuple[int, str]:
        """Roda o comando no banco atual (`self.db`) com estas versões, na ordem."""
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o755)
            root = Path(tmp).resolve()
            for v in versions:
                path = (root / v["file_path"]).resolve()
                if not path.is_relative_to(root):
                    raise Failure(f"Caminho de arquivo inválido: {v['file_path']}")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(v["content"] + "\n", encoding="utf-8")
            (root / "master.json").write_text(json.dumps(
                {"databaseChangeLog": [{"include": {"file": v["file_path"]}} for v in versions]}))
            subprocess.run(["chmod", "-R", "a+rX", tmp], check=True)
            host, port = self.address
            return self.low(["liquibase", "--show-banner=false", f"--search-path={tmp}", "--changelog-file=master.json",
                             f"--url=jdbc:postgresql://{host}:{port}/{self.db}", command], tick)


def last_error(output: str) -> str:
    """A parte da saída que explica a falha: a linha do erro do Postgres, ou a última com cara de erro."""
    lines = [line.strip() for line in output.splitlines()]
    hits = [line for line in lines if "ERROR:" in line] or [line for line in lines if "error" in line.lower()]
    found = hits[-1] if hits else output.strip()[-500:]
    return found[max(found.find("ERROR:"), 0):][:1000]


# --- laço ------------------------------------------------------------------

def join_network(docker: Docker) -> bool:
    """Garante a rede hub-local e entra nela. Devolve se o agente roda na rede do host."""
    if not docker.call("GET", "/networks", filters=json.dumps({"name": [f"^{NETWORK}$"]})):
        docker.call("POST", "/networks/create", {"Name": NETWORK, "Labels": {LABEL: "network"}})
    me = docker.call("GET", f"/containers/{socket.gethostname()}/json", ok=(404,))
    if not me.get("Id") or me["HostConfig"]["NetworkMode"] == "host":
        return True
    if NETWORK not in me["NetworkSettings"]["Networks"]:
        docker.call("POST", f"/networks/{NETWORK}/connect", {"Container": me["Id"]})
    return False


def heartbeat(hub: Hub) -> None:
    """Sinal de vida à parte, para a tela não achar que o agente caiu no meio de um pedido demorado."""
    while True:
        time.sleep(5)
        try:
            hub.call("POST", "/poll", {"take": False}, timeout=10)
        except HubError:
            pass                       # quem avisa é o laço principal


def handle(hub: Hub, docker: Docker, data: dict, host_network: bool) -> None:
    say(f"{data['kind']} {data['name']}")
    job, error = None, None
    try:
        job = Job(hub, docker, data, host_network)
        job.run()
    except Canceled:
        say("cancelado")
        return
    except (Failure, DockerError) as e:
        error = str(e)
    except HubError:
        raise
    except Exception as e:             # um erro daqui vira falha do pedido, não derruba o agente
        error = f"Erro no agente: {type(e).__name__}: {e}"
    if error is not None:
        say(f"falhou: {error}")
        if job and job.kind in ("create", "recreate"):
            job.fail_step()
            try:
                job.report()
            except Canceled:
                return
    hub.insist("POST", f"/jobs/{data['id']}/result",
               {"ok": error is None, "error": error and error[:4000],
                "log": ("\n".join(job.log)[-100_000:] or None) if job else None,
                **(job.dumps if job and error is None else {})}, timeout=120)
    if error is None:
        say("pronto")


def main() -> None:
    url, token = os.environ.get("HUB_URL", ""), os.environ.get("HUB_TOKEN", "")
    if not url or not token:
        sys.exit("Faltam HUB_URL e HUB_TOKEN. Copie o comando da tela Ambientes locais do hub.")
    hub, docker = Hub(url, token), Docker()
    try:
        version, host_network = docker.version(), join_network(docker)
    except DockerError as e:
        sys.exit(f"Sem acesso ao Docker ({e}). O comando precisa de -v {SOCKET}:{SOCKET}")
    threading.Thread(target=heartbeat, args=(hub,), daemon=True).start()
    say(f"agente no ar: Docker {version}, hub {url}")
    last = ""
    while True:
        wait = POLL_SECONDS
        try:
            found = [{"uid": c["Labels"][LABEL], "state": "running" if c["State"] == "running" else "stopped"}
                     for c in docker.mine()]
            job = hub.call("POST", "/poll", {"docker_version": version, "containers": found})["job"]
            if last:
                say("de volta")
            last = ""
            if job:
                handle(hub, docker, job, host_network)
                continue
        except (HubError, DockerError) as e:
            if str(e) != last:
                say(str(e))
            last = str(e)
            wait = 30 if getattr(e, "status", 0) in (401, 403) else 5
        time.sleep(wait)


if __name__ == "__main__":
    main()
