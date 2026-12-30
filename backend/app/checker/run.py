"""Checker: pega um `check_run` em `queued` e roda os checks dele.

Fluxo (quadro "Fluxo do checker"): banco de teste copiado do modelo do escopo (baseline + `main` até a vN) →
aplica o que falta da `main` → foto S0 →
dry-run → lint → aplicar (S1) → desfazer (S2 = S0?) → reaplicar → apaga o banco → grava o resultado.
Todos os passos rodam, mesmo se um falhar; o passo que depende de outro que falhou fica `skipped`.

- `failed`: a migration tem problema → decisão automática `rejected` e requisição `rejected`.
- `succeeded`: requisição vai para `awaiting_dba`.
- `error`: problema do hub (baseline, banco de teste, Git, `main`) → sem decisão; requisição continua.
Só o commit mais recente da requisição muda o status dela.

O checker só conhece o Postgres dos checks (HUB_CHECK_DB_*). Nunca recebe credencial de banco real.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import psycopg
from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .. import baselines as baselines_mod
from .. import alerts, heartbeat, lint_rules, releases
from ..schema_state import KNOWN_SCOPES, schema_order
from ..generation import scope_label, target_labels
from ..git import GitError, GitProvider
from . import lint as lint_mod
from . import schema
from .liquibase import Liquibase, changeset_rollback_sql, changeset_sql

log = logging.getLogger("hub.checker")

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
LOG_LIMIT = 100_000


@dataclass(frozen=True)
class CheckerConfig:
    check_host: str
    check_port: int
    check_user: str
    check_password: str
    baseline_path: Path | None
    step_timeout: int = 120
    baselines_dir: Path | None = None  # uma baseline por escopo: whitelabel.* e client-<nome>.* (.sql ou .dump)

    @classmethod
    def from_env(cls) -> "CheckerConfig":
        baseline = os.environ.get("HUB_BASELINE_PATH")
        return cls(
            check_host=os.environ.get("HUB_CHECK_DB_HOST", "check-db"),
            check_port=int(os.environ.get("HUB_CHECK_DB_PORT", "5432")),
            check_user=os.environ.get("HUB_CHECK_DB_USER", "postgres"),
            check_password=os.environ["HUB_CHECK_DB_PASSWORD"],
            baseline_path=Path(baseline) if baseline else None,
            step_timeout=int(os.environ.get("HUB_CHECK_STEP_TIMEOUT", "120")),
            baselines_dir=Path(os.environ["HUB_BASELINES_PATH"]) if os.environ.get("HUB_BASELINES_PATH") else None,
        )

    def admin_conn(self) -> Connection:
        return psycopg.connect(host=self.check_host, port=self.check_port, user=self.check_user,
                               password=self.check_password, dbname="postgres", autocommit=True)


class InfraError(Exception):
    """Problema do hub, não da migration. Vira `error` e não gera decisão."""


@dataclass
class Outcome:
    steps: list[dict[str, Any]] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    generated_sql: str | None = None
    rollback_sql: str | None = None   # o SQL que desfaz o changeset (rollback-count-sql), base da reversão
    findings: list[dict] = field(default_factory=list)
    schema_diff: str | None = None
    error: str | None = None
    baseline: str | None = None
    base: dict[str, Any] | None = None   # sobre o que o check rodou (releases.check_base)
    on_step: Callable[[list[dict[str, Any]]], None] | None = None   # avisa a cada passo terminado (andamento na tela)

    def step(self, name: str, status: str, seconds: float = 0.0, detail: str | None = None,
             findings: int | None = None) -> None:
        s = {"name": name, "status": status, "seconds": seconds, "detail": detail}
        self.steps.append(s if findings is None else {**s, "findings": findings})
        if self.on_step:
            self.on_step(self.steps)

    def failed_steps(self) -> list[dict]:
        return [s for s in self.steps if s["status"] == FAILED]

    def status(self) -> str:
        if self.error:
            return "error"
        return "failed" if self.failed_steps() else "succeeded"

    def result(self) -> dict[str, Any]:
        return {"steps": self.steps, "generated_sql": self.generated_sql, "rollback_sql": self.rollback_sql, "lint": self.findings,
                "warnings": [f for f in self.findings if f["level"] == lint_mod.WARNING],
                "schema_diff": self.schema_diff, "error": self.error, "baseline": self.baseline,
                "base": self.base}


# --- baseline --------------------------------------------------------------

DEFAULT_BASELINE = "padrão (HUB_BASELINE_FILE)"


@dataclass(frozen=True)
class BaselineSource:
    """De onde vem a baseline (versão 0) de um check: do repositório de changelogs (`commit`) ou de um arquivo local."""
    name: str                       # o que aparece no resultado do check
    digest: str = ""                # sha256 do conteúdo: o nome do modelo (`baseline_<digest>`)
    path: Path | None = None        # arquivo local (pasta HUB_BASELINES_DIR ou HUB_BASELINE_FILE)
    commit: str | None = None       # commit da main com `file_path` (tabela scope.baselines)
    file_path: str | None = None


def _local_source(path: Path | None, name: str) -> BaselineSource:
    if path is None or not path.is_file():
        return BaselineSource(name=name, path=path)
    return BaselineSource(name=name, digest=hashlib.sha256(path.read_bytes()).hexdigest(), path=path)


def choose_baseline(cfg: CheckerConfig, hub: Connection | None, scope: str) -> BaselineSource:
    """A v0 do escopo (`whitelabel` ou `<cliente>`), nesta ordem:

    1. a registrada no repositório de changelogs (scope.baselines): o dump que o DBA subiu;
    2. transição, enquanto nada foi registrado: `<escopo>.dump|.sql` na pasta HUB_BASELINES_DIR;
    3. a baseline única de HUB_BASELINE_FILE.
    """
    if hub is not None:
        row = baselines_mod.current(hub, scope)
        if row:
            return BaselineSource(name=f"{row['file_path']}@{row['commit_sha'][:12]}", digest=row["sha256"],
                                  commit=row["commit_sha"], file_path=row["file_path"])
    d = cfg.baselines_dir
    if d is not None and d.is_dir():
        for ext in (".dump", ".sql"):
            if (d / f"{scope_label(scope)}{ext}").is_file():
                return _local_source(d / f"{scope_label(scope)}{ext}", f"{scope_label(scope)}{ext}")
    return _local_source(cfg.baseline_path, DEFAULT_BASELINE)


def _drop(admin: Connection, name: str) -> None:
    admin.execute(sql.SQL("ALTER DATABASE {} WITH IS_TEMPLATE false").format(sql.Identifier(name)))
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


# Os modelos são divididos por todos os checkers (e pelo deployer, no drift). Quem monta, copia ou lê um modelo segura
# o lock dele no check-db: sem isso, dois checkers montariam o mesmo `_b` um por cima do outro, e um poderia apagar o
# modelo antigo que o outro ia copiar. O lock é da conexão: se o processo cai, o Postgres solta.
TEMPLATE_KEY = "hashtext('hub-template'), hashtext(%s)"


@contextmanager
def template_lock(cfg: CheckerConfig, name: str) -> Iterator[None]:
    """Um processo por vez no modelo `name` (o prefixo dos modelos de um escopo ou o nome do modelo da baseline)."""
    with cfg.admin_conn() as admin:
        admin.execute(f"SELECT pg_advisory_lock({TEMPLATE_KEY})", (name,))
        yield


def _baseline_template(cfg: CheckerConfig, provider: GitProvider, src: BaselineSource) -> str:
    """Restaura a baseline uma vez num banco modelo `baseline_<sha256>`; o modelo da `main` parte dele."""
    if src.commit is None and (src.path is None or not src.path.is_file()):
        raise InfraError(f"baseline não encontrada: {src.path}")
    name = f"baseline_{src.digest[:12]}"
    with template_lock(cfg, name), cfg.admin_conn() as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            return name
        with tempfile.TemporaryDirectory() as tmp:
            path = src.path
            if src.commit is not None:
                path = Path(tmp) / "baseline.sql"
                path.write_text(provider.read_file(src.commit, src.file_path) + "\n")
                os.chmod(tmp, 0o755)
            building = f"{name}_building"
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(building)))
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(building)))
            env = {**os.environ, "PGPASSWORD": cfg.check_password}
            conn_args = ["-h", cfg.check_host, "-p", str(cfg.check_port), "-U", cfg.check_user, "-d", building]
            is_custom = path.read_bytes()[:5] == b"PGDMP"
            cmd = (["pg_restore", "--no-owner", "--no-privileges", "--exit-on-error", *conn_args, str(path)] if is_custom
                   else ["psql", "-v", "ON_ERROR_STOP=1", "-q", *conn_args, "-f", str(path)])
            r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise InfraError(f"baseline não restaurou: {r.stderr.strip()[:2000]}")
        admin.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(building), sql.Identifier(name)))
        admin.execute(sql.SQL("ALTER DATABASE {} WITH IS_TEMPLATE true ALLOW_CONNECTIONS false")
                      .format(sql.Identifier(name)))
        log.info("baseline %s restaurada no modelo %s", src.name, name)
    return name


def main_version(hub: Connection) -> int:
    return hub.execute("SELECT coalesce(max(version_number), 0) AS v FROM migrations").fetchone()["v"]


def main_prefix(scope: str) -> str:
    """O começo do nome dos modelos de um escopo, e a chave do `template_lock` deles."""
    return f"main_{hashlib.sha1(scope.encode()).hexdigest()[:10]}_"


def main_template(cfg: CheckerConfig, hub: Connection, provider: GitProvider, scope: str,
                  src: BaselineSource) -> tuple[str, int]:
    """O cache do escopo: um banco modelo com a baseline + a `main` até a versão atual (vN), já aplicada.

    Nome `main_<escopo>_<baseline>_v<N>`: muda quando entra uma versão nova na `main` ou quando a baseline muda.
    Monta se ainda não existe e apaga os modelos antigos do mesmo escopo. Cada check copia o modelo e aplica só
    o changeset da requisição; o estado do schema do escopo é lido dele.

    Quem chama segura `template_lock(cfg, main_prefix(scope))` até terminar de copiar ou ler o modelo.
    """
    version = main_version(hub)
    prefix = main_prefix(scope)
    name = f"{prefix}{src.digest[:10]}_v{version}"
    build_template(cfg, hub, provider, scope, src, prefix, name, upto=version)
    return name, version


def build_template(cfg: CheckerConfig, hub: Connection, provider: GitProvider, scope: str, src: BaselineSource,
                   prefix: str, name: str, upto: int | None = None, versions: list[int] | None = None) -> str:
    """Monta o banco modelo `name` (baseline + versões da `main`: até `upto`, ou só as de `versions`) se ele ainda
    não existe, e apaga os outros modelos com o mesmo `prefix`."""
    base = _baseline_template(cfg, provider, src)
    with cfg.admin_conn() as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            return name
        building = f"{name}_b"
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(building)))
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(building), sql.Identifier(base)))
    lb = Liquibase(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user, password=cfg.check_password,
                   timeout=cfg.step_timeout)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            os.chmod(workdir, 0o755)
            master_main, _ = _write_changelogs(hub, provider, None, workdir, upto=upto, versions=versions)
            r = lb.run(building, workdir, master_main, ["update"], label_filter=_labels(scope))
        if not r.ok:
            raise InfraError(f"a main não aplicou sobre a baseline: {_last_error(r.output)}")
        with cfg.admin_conn() as admin:
            admin.execute(sql.SQL("ALTER DATABASE {} RENAME TO {}").format(sql.Identifier(building), sql.Identifier(name)))
            admin.execute(sql.SQL("ALTER DATABASE {} WITH IS_TEMPLATE true").format(sql.Identifier(name)))
            old = admin.execute("SELECT datname FROM pg_database WHERE datname LIKE %s AND datname <> %s",
                                (prefix.replace("_", "\\_") + "%", name)).fetchall()
            for (db,) in old:
                _drop(admin, db)
    except BaseException:
        with cfg.admin_conn() as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(building)))
        raise
    log.info("modelo %s montado (escopo %s, %s, %s)", name, scope, src.name,
             f"main v{upto}" if versions is None else f"versões {versions}")
    return name


def cleanup_leftovers(cfg: CheckerConfig, hub: Connection | None = None) -> None:
    """Apaga bancos run_*, state_* (versões antigas do hub) e modelos pela metade de execuções interrompidas.

    Com `hub`, não apaga o `run_<id>` de um check que outro checker está rodando agora (lock do check preso). O modelo
    pela metade que outro checker está montando (lock do modelo preso) também fica."""
    with cfg.admin_conn() as admin:
        for (db,) in admin.execute("""SELECT datname FROM pg_database WHERE datname LIKE 'run\\_%'
                                      OR datname LIKE 'state\\_%' OR datname LIKE 'main\\_%\\_b'""").fetchall():
            check_id = db[len("run_"):] if db.startswith("run_") else ""
            if hub is not None and check_id.isdigit():
                if not hub.execute(LOCK, (int(check_id),)).fetchone()["ok"]:
                    continue  # outro checker está rodando este check
                try:
                    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
                finally:
                    hub.execute(UNLOCK, (int(check_id),))
            elif db.startswith("main_"):
                prefix = db[:len(main_prefix(""))]
                if not admin.execute(f"SELECT pg_try_advisory_lock({TEMPLATE_KEY})", (prefix,)).fetchone()[0]:
                    continue  # outro checker está montando este modelo
                try:
                    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
                finally:
                    admin.execute(f"SELECT pg_advisory_unlock({TEMPLATE_KEY})", (prefix,))
            else:
                admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
            log.info("banco de teste esquecido apagado: %s", db)


# --- changelog montado na hora ---------------------------------------------

def _labels(scope: str) -> str:
    """Filtro de label do escopo: `whitelabel` no whitelabel; `whitelabel or <cliente>` num cliente."""
    return target_labels(scope)


def _write_changelogs(hub: Connection, provider: GitProvider, job: dict | None, workdir: Path,
                      upto: int | None = None, versions: list[int] | None = None) -> tuple[str, str]:
    """Escreve os arquivos da `main` (na ordem do version_number, até `upto`, ou só os de `versions`) e o do PR.
    Devolve (master_main, master_pr). Sem `job`, só a `main` (master_pr fica igual ao master_main)."""
    main = hub.execute(
        """SELECT file_path, merge_commit_sha FROM migrations
           WHERE version_number IS NOT NULL AND version_number <= coalesce(%s, version_number)
             AND (%s::int[] IS NULL OR version_number = ANY(%s::int[]))
           ORDER BY version_number""", (upto, versions, versions)).fetchall()
    for m in main:
        (workdir / m["file_path"]).parent.mkdir(parents=True, exist_ok=True)
        (workdir / m["file_path"]).write_text(provider.read_file(m["merge_commit_sha"], m["file_path"]) + "\n")
    includes = [m["file_path"] for m in main]
    def master(files: list[str]) -> str:
        return json.dumps({"databaseChangeLog": [{"include": {"file": f}} for f in files]})

    (workdir / "master_main.json").write_text(master(includes))
    if job is None:
        return "master_main.json", "master_main.json"
    pr_file = workdir / job["file_path"]
    pr_file.parent.mkdir(parents=True, exist_ok=True)
    pr_file.write_text(provider.read_file(job["commit_sha"], job["file_path"]) + "\n")
    (workdir / "master_pr.json").write_text(master(includes + [job["file_path"]]))
    return "master_main.json", "master_pr.json"


# --- execução --------------------------------------------------------------

def _save_progress(hub: Connection, check_run_id: int, steps: list[dict[str, Any]]) -> None:
    """Os passos já terminados, para a tela mostrar o check ao vivo. É só enfeite: se não gravar, o check segue."""
    try:
        hub.execute("UPDATE check_runs SET progress = %s WHERE id = %s AND status = 'running'",
                    (Jsonb([{k: s[k] for k in ("name", "status", "seconds", "findings") if k in s} for s in steps]), check_run_id))
    except psycopg.Error as e:
        log.warning("não gravei o andamento do check %s: %s", check_run_id, e)


def execute(cfg: CheckerConfig, hub: Connection, provider: GitProvider, job: dict) -> Outcome:
    """O check da migration no escopo dela: parte da v0 do escopo e das versões que valem para ele."""
    return _execute_one(cfg, hub, provider, job, job["scope"], f"run_{job['check_run_id']}")


def _execute_one(cfg: CheckerConfig, hub: Connection, provider: GitProvider, job: dict, scope: str,
                 database: str) -> Outcome:
    """O check num banco: copia o modelo dele (baseline + main até a vN), aplica, desfaz e reaplica."""
    out = Outcome(on_step=lambda steps: _save_progress(hub, job["check_run_id"], steps))
    lb = Liquibase(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user, password=cfg.check_password,
                   timeout=cfg.step_timeout)
    labels = _labels(scope)
    snap = dict(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user, password=cfg.check_password,
                database=database, timeout=cfg.step_timeout)

    def lb_step(name, master, command):
        r = lb.run(database, workdir, master, command, label_filter=labels)
        out.log.append(f"### {name}: {' '.join(command)} --label-filter={labels} (exit {r.exit_code}, {r.seconds}s)\n"
                       f"{r.output}")
        return r

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        os.chmod(workdir, 0o755)
        try:
            # Preparar: falha aqui é problema do hub, não da migration
            t0 = time.monotonic()
            try:
                # Antes de ler os arquivos: se algo entrar no meio, o check conta como desatualizado, nunca o contrário.
                out.base = releases.check_base(hub, scope)
                src = choose_baseline(cfg, hub, scope)
                out.baseline = src.name
                with template_lock(cfg, main_prefix(scope)):   # até a cópia: ninguém apaga o modelo no meio
                    template, version = main_template(cfg, hub, provider, scope, src)
                    with cfg.admin_conn() as admin:
                        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                            sql.Identifier(database), sql.Identifier(template)))
                out.log.append(f"### baseline: {out.baseline}\n### modelo: {template} (baseline + main até v{version})")
                master_main, master_pr = _write_changelogs(hub, provider, job, workdir)
                r = lb_step("preparar", master_main, ["update"])  # só aplica o que entrou na main depois do modelo
                if not r.ok:
                    raise InfraError("a main não aplicou no banco de teste")
                s0 = schema.snapshot(**snap)
            except (InfraError, GitError, psycopg.Error, RuntimeError, OSError) as e:
                out.error = f"{type(e).__name__}: {e}"
                out.step("preparar", FAILED, round(time.monotonic() - t0, 2), out.error)
                return out
            out.step("preparar", PASSED, round(time.monotonic() - t0, 2))

            # Dry-run
            r = lb_step("dry-run", master_pr, ["update-sql"])
            out.generated_sql = changeset_sql(r.output, job["file_path"], job["changeset_id"]) if r.ok else None
            if r.ok and out.generated_sql:
                out.step("dry-run", PASSED, r.seconds)
            else:
                out.step("dry-run", FAILED, r.seconds, "update-sql falhou" if not r.ok else "o changeset não gerou SQL")

            # Lint
            if out.generated_sql:
                try:
                    with cfg.admin_conn() as admin:
                        pg_version = admin.execute("SHOW server_version").fetchone()[0].split()[0]
                    t_lint = time.monotonic()
                    config = lint_rules.load(hub)
                    findings = lint_mod.lint(out.generated_sql, pg_version, config)
                    out.findings = [f.to_dict() for f in findings]
                    cmd = " ".join(lint_mod.squawk_command(out.generated_sql, pg_version, config))
                    lines = [f"[{f.level}] {f.rule}: {f.message}\n    {f.statement}" for f in findings]
                    out.log.append(f"### lint: {cmd} + regra irreversible + {len(config.house)} regra(s) da casa "
                                   f"({len(findings)} achado(s), "
                                   f"{round(time.monotonic() - t_lint, 2)}s)\n" + ("\n".join(lines) or "nenhum achado"))
                except (lint_mod.SquawkError, lint_mod.HouseRulesError, psycopg.Error) as e:
                    out.error = f"{type(e).__name__}: {e}"
                    out.log.append(f"### lint: falhou\n{out.error}")
                    out.step("lint", FAILED, 0.0, out.error)
                    return out
                errors = [f for f in out.findings if f["level"] == lint_mod.ERROR]
                out.step("lint", FAILED if errors else PASSED, 0.0,
                         "; ".join(f["message"] for f in errors) or None, findings=len(out.findings))
            else:
                out.step("lint", SKIPPED, 0.0, "sem SQL do dry-run")

            # Aplicar
            r = lb_step("aplicar", master_pr, ["update"])
            applied = r.ok
            if applied:
                s1 = schema.snapshot(**snap)
                out.schema_diff = schema.diff(s0, s1)
                out.step("aplicar", PASSED, r.seconds)
            else:
                out.step("aplicar", FAILED, r.seconds, _last_error(r.output))

            # Desfazer
            reverted = False
            if applied:
                # Antes de desfazer, guarda o SQL do rollback: é ele que vira a requisição de reversão da versão.
                rs = lb.run(database, workdir, master_pr, ["rollback-count-sql", "--count=1"], label_filter=labels)
                if rs.ok:
                    out.rollback_sql = changeset_rollback_sql(rs.output, job["file_path"], job["changeset_id"]) or None
                r = lb_step("desfazer", master_pr, ["rollback-count", "--count=1"])
                if not r.ok:
                    out.step("desfazer", FAILED, r.seconds, _last_error(r.output))
                else:
                    s2 = schema.snapshot(**snap)
                    if schema.canonical(s2) == schema.canonical(s0):
                        reverted = True
                        out.step("desfazer", PASSED, r.seconds)
                    else:
                        rb_diff = schema.diff(s0, s2)
                        out.log.append("### desfazer (diff): schema antes de aplicar × depois do rollback\n" + rb_diff)
                        out.step("desfazer", FAILED, r.seconds, schema.diff_summary(rb_diff))
            else:
                out.step("desfazer", SKIPPED, 0.0, "aplicar falhou")

            # Reaplicar
            if reverted:
                r = lb_step("reaplicar", master_pr, ["update"])
                out.step("reaplicar", PASSED if r.ok else FAILED, r.seconds, None if r.ok else _last_error(r.output))
            else:  # reaplicar sobre um schema que não voltou ao S0 só repetiria o erro do desfazer
                out.step("reaplicar", SKIPPED, 0.0, "desfazer falhou" if applied else "aplicar falhou")
            return out
        finally:
            try:
                with cfg.admin_conn() as admin:
                    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(database)))
            except psycopg.Error as e:
                log.warning("não consegui apagar %s: %s", database, e)


# --- estado do schema por escopo -------------------------------------------

_USER_TABLES = """
    n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg\\_%%'
    AND c.relname NOT IN ('databasechangelog', 'databasechangeloglock')
"""

COLUMNS_QUERY = f"""
    SELECT n.nspname || '.' || c.relname || '.' || a.attname AS key,
           format_type(a.atttypid, a.atttypmod) AS type,
           pg_get_expr(d.adbin, d.adrelid) AS "default",
           NOT a.attnotnull AS nullable,
           a.attidentity <> '' AS identity,
           EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.oid AND i.indisprimary
                   AND a.attnum = ANY (i.indkey)) AS pk,
           a.attnum AS pos
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped AND {_USER_TABLES}
"""

INDEXES_QUERY = f"""
    SELECT n.nspname AS schema, c.relname AS "table", ic.relname AS name, i.indisunique AS unique,
           i.indisprimary AS primary,
           ARRAY(SELECT pg_get_indexdef(i.indexrelid, k, true)
                 FROM generate_series(1, i.indnkeyatts) k) AS columns
    FROM pg_index i
    JOIN pg_class ic ON ic.oid = i.indexrelid
    JOIN pg_class c ON c.oid = i.indrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE {_USER_TABLES}
    ORDER BY 1, 2, 3
"""

FOREIGN_KEYS_QUERY = f"""
    SELECT n.nspname AS schema, c.relname AS "table", con.conname AS name,
           ARRAY(SELECT a.attname FROM unnest(con.conkey) WITH ORDINALITY k(attnum, ord)
                 JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum ORDER BY k.ord) AS columns,
           rn.nspname || '.' || rc.relname AS references_table,
           ARRAY(SELECT a.attname FROM unnest(con.confkey) WITH ORDINALITY k(attnum, ord)
                 JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.attnum ORDER BY k.ord)
             AS references_columns
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_namespace n ON n.oid = c.relnamespace
    JOIN pg_class rc ON rc.oid = con.confrelid
    JOIN pg_namespace rn ON rn.oid = rc.relnamespace
    WHERE con.contype = 'f' AND {_USER_TABLES}
    ORDER BY 1, 2, 3
"""

SEQUENCES_QUERY = f"""
    SELECT n.nspname || '.' || c.relname AS name
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind = 'S' AND {_USER_TABLES}
    ORDER BY 1
"""


def read_schema(cfg: CheckerConfig, database: str) -> tuple[dict[str, dict[str, Any]], dict[str, list]]:
    """(colunas, objetos) do banco montado.

    colunas: {"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}} (a geração usa default e
    nullable). objetos: {"indexes": [...], "foreign_keys": [...], "sequences": [...]}.
    """
    with psycopg.connect(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user,
                         password=cfg.check_password, dbname=database, row_factory=dict_row) as conn:
        columns = {r.pop("key"): r for r in conn.execute(COLUMNS_QUERY).fetchall()}
        objects = {
            "indexes": conn.execute(INDEXES_QUERY).fetchall(),
            "foreign_keys": conn.execute(FOREIGN_KEYS_QUERY).fetchall(),
            "sequences": [r["name"] for r in conn.execute(SEQUENCES_QUERY).fetchall()],
        }
    return columns, objects


def schema_interval_hours() -> float:
    """De quanto em quanto tempo o schema de cada escopo é relido sozinho, mesmo sem versão nova: a rotina diária dos
    Diagramas (HUB_DIAGRAM_INTERVAL_HOURS, padrão 24; 0 desliga)."""
    return float(os.environ.get("HUB_DIAGRAM_INTERVAL_HOURS", "24"))


def stale_scopes(hub: Connection) -> tuple[list[str], int]:
    """Escopos sem estado, com estado de uma `main` diferente da atual ou lidos há mais de `schema_interval_hours`,
    e a versão atual da `main`. Os da rotina diária vão por último: o estado deles ainda vale.
    Registrar uma v0 marca o estado com main_version = -1 (ver app/baselines.py)."""
    hours = schema_interval_hours()
    current = main_version(hub)
    rows = hub.execute(
        f"""SELECT s.scope FROM ({KNOWN_SCOPES}) s
            LEFT JOIN scope_schema ss ON ss.scope = s.scope
            WHERE ss.scope IS NULL OR ss.main_version <> %(current)s
               OR (%(secs)s > 0 AND ss.taken_at < now() - make_interval(secs => %(secs)s))
            ORDER BY ss.main_version IS NOT DISTINCT FROM %(current)s, s.scope""",
        {"current": current, "secs": hours * 3600}).fetchall()
    return [r["scope"] for r in rows], current


REFRESH_RETRY_SECONDS = 60.0
_REFRESH_FAILED: dict[str, float] = {}  # escopo → quando falhou; tenta de novo depois de REFRESH_RETRY_SECONDS


def refresh_scope_schema(cfg: CheckerConfig, hub: Connection, provider: GitProvider) -> bool:
    """Com a fila vazia: monta (ou reaproveita) o modelo de um escopo desatualizado (v0 + versões que valem para ele)
    e lê o schema dele. Devolve False se não havia nada para refazer agora. Erros ficam no log; a próxima volta tenta
    de novo. Se a v0 do escopo mudar durante a leitura, a leitura é descartada e o escopo fica para a próxima volta."""
    scopes, _ = stale_scopes(hub)
    now = time.monotonic()
    scope = next((s for s in scopes if now - _REFRESH_FAILED.get(s, -REFRESH_RETRY_SECONDS) >= REFRESH_RETRY_SECONDS),
                 None)
    if scope is None:
        return False
    heartbeat.doing("schema", scope=scope)
    try:
        src = choose_baseline(cfg, hub, scope)
        with template_lock(cfg, main_prefix(scope)):   # lendo o modelo, ninguém consegue copiá-lo
            template, version = main_template(cfg, hub, provider, scope, src)
            columns, objects = read_schema(cfg, template)
        if choose_baseline(cfg, hub, scope).digest != src.digest:
            log.info("a v0 de %s mudou durante a leitura; lê de novo na próxima volta", scope)
            return True
        old = hub.execute("SELECT columns, objects FROM scope_schema WHERE scope = %s", (scope,)).fetchone()
        # A ordem de antes, gravada ou calculada do estado antigo, para a cor de cada schema não mudar nos Diagramas.
        before = schema_order(old["columns"], old["objects"].get("schema_order", [])) if old else []
        objects["schema_order"] = schema_order(columns, before)
        hub.execute(
            """INSERT INTO scope_schema (scope, main_version, baseline, columns, objects, taken_at)
               VALUES (%s, %s, %s, %s, %s, now())
               ON CONFLICT (scope) DO UPDATE SET main_version = EXCLUDED.main_version,
                 baseline = EXCLUDED.baseline, columns = EXCLUDED.columns, objects = EXCLUDED.objects,
                 taken_at = now()""",
            (scope, version, src.name, Jsonb(columns), Jsonb(objects)))
        log.info("estado do escopo %s lido de %s (%s colunas)", scope, template, len(columns))
    except (InfraError, GitError, psycopg.Error, RuntimeError, OSError) as e:
        log.warning("não consegui ler o estado do escopo %s: %s: %s", scope, type(e).__name__, e)
        _REFRESH_FAILED[scope] = time.monotonic()
        return False
    return True


def _last_error(output: str) -> str:
    lines = [l for l in output.splitlines() if "ERROR" in l or "Error" in l or "ERRO" in l]
    return (lines[-1] if lines else output[-500:]).strip()[:1000]


# --- fila e registro -------------------------------------------------------

PICK = """
    SELECT cr.id AS check_run_id, cr.batch, m.id AS migration_id, m.request_id, m.commit_sha,
           m.file_path, m.changeset_id, m.scope
    FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
    WHERE cr.status = 'queued' {only}
    ORDER BY cr.created_at, cr.id
    LIMIT 1
    FOR UPDATE OF cr SKIP LOCKED
"""


WAITING = """SELECT count(*) AS n FROM check_runs
             WHERE status = 'queued' AND created_at <= now() - make_interval(secs => %s)"""


def waiting(hub: Connection, seconds: float) -> int:
    """Quantos checks estão na fila há mais de `seconds` (para o app/scaler.py)."""
    return hub.execute(WAITING, (seconds,)).fetchone()["n"]


def _reason(runs: list[dict]) -> str:
    """O motivo da reprovação: os passos que falharam em cada banco da rodada (com o banco, se for mais de um)."""
    many = len(runs) > 1
    parts = [f"{(r['scope'] or '?') + ' · ' if many else ''}{s['name']}: {s['detail'] or 'falhou'}"
             for r in runs if r["status"] == "failed" for s in (r["result"] or {}).get("steps", [])
             if s["status"] == FAILED]
    return "Checks reprovaram. " + " | ".join(parts)


# Advisory lock por check, de sessão: o checker que pega um check segura o lock dele até gravar o resultado. Se o
# processo cai, a conexão fecha e o Postgres solta o lock; assim, um check `running` sem ninguém segurando o lock
# ficou órfão, e um com o lock preso está sendo rodado agora por outro checker. Não depende de relógio nem de
# heartbeat (um check lento não é confundido com um morto). O id é bigint e a chave dupla do Postgres é int: o
# resto da divisão só faria dois checks (com ids a 2^31 de distância) dividirem a chave, nunca soltar uma trava.
LOCK = "SELECT pg_try_advisory_lock(hashtext('hub-check'), (%s::bigint %% 2147483648)::int) AS ok"
UNLOCK = "SELECT pg_advisory_unlock(hashtext('hub-check'), (%s::bigint %% 2147483648)::int)"

INTERRUPTED = ("O checker parou no meio deste check (o processo caiu ou foi reiniciado) e ele não terminou. "
               "Não é um problema da migration: rode de novo com o \"testar agora\".")


def run_check_one(hub: Connection, provider: GitProvider, cfg: CheckerConfig,
                  only_check_run_id: int | None = None) -> bool:
    """Roda o próximo check da fila. Devolve False se a fila está vazia. `hub` em autocommit."""
    with hub.transaction():
        only = "AND cr.id = %s" if only_check_run_id is not None else ""
        job = hub.execute(PICK.format(only=only), (only_check_run_id,) if only else ()).fetchone()
        if job is None:
            return False
        # O lock entra antes do `running` ficar visível: nenhum outro checker vê o check rodando sem o lock preso.
        if not hub.execute(LOCK, (job["check_run_id"],)).fetchone()["ok"]:
            return False
        try:
            hub.execute("UPDATE check_runs SET status = 'running', started_at = now(), progress = '[]' WHERE id = %s",
                        (job["check_run_id"],))
            # O checker pegou: a requisição sai de awaiting_checks para checking (só se é o commit mais recente).
            hub.execute("""UPDATE requests SET status = 'checking', updated_at = now()
                           WHERE id = %s AND status = 'awaiting_checks'
                             AND %s = (SELECT max(id) FROM migrations WHERE request_id = %s)""",
                        (job["request_id"], job["migration_id"], job["request_id"]))
        except BaseException:
            hub.execute(UNLOCK, (job["check_run_id"],))
            raise

    try:
        heartbeat.doing("check", check_run_id=job["check_run_id"], request_id=job["request_id"])
        log.info("check %s (requisição %s, commit %s)", job["check_run_id"], job["request_id"], job["commit_sha"][:12])
        try:
            outcome = execute(cfg, hub, provider, job)
        except Exception as e:  # qualquer coisa inesperada é problema do hub
            outcome = Outcome(error=f"{type(e).__name__}: {e}")
            log.exception("erro inesperado no check %s", job["check_run_id"])
        _finish(hub, job, outcome)
    finally:
        hub.execute(UNLOCK, (job["check_run_id"],))
    log.info("check %s terminou: %s", job["check_run_id"], outcome.status())
    return True


def _finish(hub: Connection, job: dict, outcome: Outcome) -> bool:
    """Grava o resultado do check e, se ele fecha a rodada, decide a requisição. Só mexe num check `running`;
    devolve False se ele já não estava (outro checker gravou antes). `job`: check_run_id, batch, migration_id,
    request_id. Quem chama segura o lock do check."""
    status = outcome.status()
    with hub.transaction():
        # Trava a migration: dois checkers terminando checks da mesma rodada decidem um depois do outro.
        hub.execute("SELECT 1 FROM migrations WHERE id = %s FOR UPDATE", (job["migration_id"],))
        if not hub.execute(
                """UPDATE check_runs SET status = %s, result = %s, progress = NULL, log = %s, finished_at = now()
                   WHERE id = %s AND status = 'running' RETURNING id""",
                (status, Jsonb(outcome.result()), "\n\n".join(outcome.log)[-LOG_LIMIT:], job["check_run_id"])).fetchone():
            return False
        latest = hub.execute("SELECT max(id) AS id FROM migrations WHERE request_id = %s",
                             (job["request_id"],)).fetchone()["id"] == job["migration_id"]
        runs = hub.execute("SELECT id, scope, status, result FROM check_runs WHERE migration_id = %s AND batch = %s "
                           "ORDER BY id", (job["migration_id"], job["batch"])).fetchall()
        newest = hub.execute("SELECT max(batch) AS b FROM check_runs WHERE migration_id = %s",
                             (job["migration_id"],)).fetchone()["b"] == job["batch"]
        done = all(r["status"] not in ("queued", "running") for r in runs)
        batch = ("failed" if any(r["status"] == "failed" for r in runs)
                 else "error" if any(r["status"] == "error" for r in runs) else "succeeded")
        if latest and newest and done and batch == "failed":
            hub.execute(
                """INSERT INTO decisions (migration_id, decision, origin, check_run_id, reason)
                   VALUES (%s, 'rejected', 'automatic', %s, %s)""",
                (job["migration_id"], job["check_run_id"], _reason(runs)[:4000]))
            if hub.execute("UPDATE requests SET status = 'rejected', updated_at = now() "
                           "WHERE id = %s AND status IN ('awaiting_checks', 'checking', 'awaiting_dba') RETURNING id",
                           (job["request_id"],)).fetchone():   # awaiting_dba: o novo teste depois que a base mudou
                alerts.emit(hub, "request.rejected_auto", request_id=job["request_id"], reason=_reason(runs)[:4000])
        elif latest and newest and done and batch == "succeeded":
            if hub.execute("UPDATE requests SET status = 'awaiting_dba', awaiting_dba_since = now(), updated_at = now() "
                           "WHERE id = %s AND status IN ('awaiting_checks', 'checking') RETURNING id",
                           (job["request_id"],)).fetchone():
                alerts.emit(hub, "request.awaiting_dba", request_id=job["request_id"])
        elif latest and newest and done and batch == "error":
            # Problema do hub: sem decisão. Volta a esperar um check (o DBA usa o "testar agora").
            hub.execute("UPDATE requests SET status = 'awaiting_checks', updated_at = now() "
                        "WHERE id = %s AND status IN ('checking', 'awaiting_dba')", (job["request_id"],))
    return True


def recover_interrupted(hub: Connection) -> int:
    """Na subida e quando um checker extra cai: checks `running` sem checker segurando o lock deles ficaram órfãos (o processo morreu no meio).
    Viram `error` com o motivo, e a rodada fecha pelas mesmas regras do fim normal: se aquele é o commit e a rodada
    mais recentes e não falta check, a requisição volta a `awaiting_checks` (ou é reprovada, se outro banco da
    rodada já reprovou). O check que outro checker está rodando agora fica como está. Devolve quantos recuperou."""
    count = 0
    for job in hub.execute("""SELECT cr.id AS check_run_id, cr.batch, cr.migration_id, m.request_id
                              FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
                              WHERE cr.status = 'running' ORDER BY cr.id""").fetchall():
        if not hub.execute(LOCK, (job["check_run_id"],)).fetchone()["ok"]:
            continue  # outro checker está neste check
        try:
            # Entre o SELECT e o lock o dono pode ter terminado: _finish só mexe se ainda está `running`.
            if _finish(hub, job, Outcome(error=INTERRUPTED)):
                count += 1
                log.warning("check %s (requisição %s) estava running sem checker: marcado como error",
                            job["check_run_id"], job["request_id"])
        finally:
            hub.execute(UNLOCK, (job["check_run_id"],))
    return count
