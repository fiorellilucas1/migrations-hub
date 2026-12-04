"""Runner de checks: pega um `check_run` em `queued` e roda o fluxo do checker.

Fluxo (quadro "Fluxo do checker"): banco de teste copiado do modelo do escopo (baseline + `main` até a vN) →
aplica o que falta da `main` → foto S0 →
dry-run → lint → aplicar (S1) → desfazer (S2 = S0?) → reaplicar → apaga o banco → grava o resultado.
Todos os passos rodam, mesmo se um falhar; o passo que depende de outro que falhou fica `skipped`.

- `failed`: a migration tem problema → decisão automática `rejected` e requisição `rejected`.
- `succeeded`: requisição vai para `awaiting_dba`.
- `error`: problema do hub (baseline, banco de teste, Git, `main`) → sem decisão; requisição continua.
Só o commit mais recente da requisição muda o status dela.

O runner só conhece o Postgres dos checks (HUB_CHECK_DB_*). Nunca recebe credencial de banco real.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import psycopg
from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .. import baselines as baselines_mod
from ..schema_state import KNOWN_SCOPES
from ..generation import is_shared, scope_label, scope_parts, target_labels
from ..git import GitError, GitProvider
from . import lint as lint_mod
from . import schema
from .liquibase import Liquibase, changeset_rollback_sql, changeset_sql

log = logging.getLogger("hub.runner")

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
LOG_LIMIT = 100_000


@dataclass(frozen=True)
class RunnerConfig:
    check_host: str
    check_port: int
    check_user: str
    check_password: str
    baseline_path: Path | None
    step_timeout: int = 120
    baselines_dir: Path | None = None  # uma baseline por escopo: whitelabel.* e client-<nome>.* (.sql ou .dump)

    @classmethod
    def from_env(cls) -> "RunnerConfig":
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
    # Um item por banco do check: {scope, status (waiting, running, succeeded, failed, error), baseline}.
    databases: list[dict[str, Any]] = field(default_factory=list)

    def step(self, name: str, status: str, seconds: float = 0.0, detail: str | None = None) -> None:
        self.steps.append({"name": name, "status": status, "seconds": seconds, "detail": detail})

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
                "databases": self.databases}


# --- baseline --------------------------------------------------------------

DEFAULT_BASELINE = "padrão (HUB_BASELINE_FILE)"


@dataclass(frozen=True)
class BaselineSource:
    """De onde vem a baseline (versão 0) de um check: do repositório de changelogs (`commit`) ou de um arquivo local."""
    name: str                       # o que aparece no resultado do check
    digest: str = ""                # sha256 do conteúdo: o nome do modelo (`baseline_<digest>`)
    path: Path | None = None        # arquivo local (pasta HUB_BASELINES_DIR ou HUB_BASELINE_FILE)
    commit: str | None = None       # commit da main com `file_path` (tabela hub.baselines)
    file_path: str | None = None


def _local_source(path: Path | None, name: str) -> BaselineSource:
    if path is None or not path.is_file():
        return BaselineSource(name=name, path=path)
    return BaselineSource(name=name, digest=hashlib.sha256(path.read_bytes()).hexdigest(), path=path)


def choose_baseline(cfg: RunnerConfig, hub: Connection | None, scope: str) -> BaselineSource:
    """A baseline do banco (escopo `<cliente>:<ambiente>`), nesta ordem:

    1. a registrada no repositório de changelogs (hub.baselines), tirada do banco no cadastro;
    2. transição, enquanto nada foi registrado: `<cliente>-<ambiente>.dump|.sql` na pasta HUB_BASELINES_DIR;
    3. a baseline única de HUB_BASELINE_FILE.
    O escopo compartilhado (`whitelabel:<ambiente>`) não tem baseline: o check dele usa a de cada banco.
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


def _baseline_template(cfg: RunnerConfig, provider: GitProvider, src: BaselineSource) -> str:
    """Restaura a baseline uma vez num banco modelo `baseline_<sha256>`; o modelo da `main` parte dele."""
    if src.commit is None and (src.path is None or not src.path.is_file()):
        raise InfraError(f"baseline não encontrada: {src.path}")
    name = f"baseline_{src.digest[:12]}"
    with cfg.admin_conn() as admin:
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


def main_template(cfg: RunnerConfig, hub: Connection, provider: GitProvider, scope: str,
                  src: BaselineSource) -> tuple[str, int]:
    """O cache do escopo: um banco modelo com a baseline + a `main` até a versão atual (vN), já aplicada.

    Nome `main_<escopo>_<baseline>_v<N>`: muda quando entra uma versão nova na `main` ou quando a baseline muda.
    Monta se ainda não existe e apaga os modelos antigos do mesmo escopo. Cada check copia o modelo e aplica só
    o changeset da requisição; o estado do schema do escopo é lido dele.
    """
    version = main_version(hub)
    base = _baseline_template(cfg, provider, src)
    prefix = f"main_{hashlib.sha1(scope.encode()).hexdigest()[:10]}_"
    name = f"{prefix}{src.digest[:10]}_v{version}"
    with cfg.admin_conn() as admin:
        if admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            return name, version
        building = f"{name}_b"
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(building)))
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(building), sql.Identifier(base)))
    lb = Liquibase(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user, password=cfg.check_password,
                   timeout=cfg.step_timeout)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            os.chmod(workdir, 0o755)
            master_main, _ = _write_changelogs(hub, provider, None, workdir, upto=version)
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
    log.info("modelo %s montado (escopo %s, %s, main v%s)", name, scope, src.name, version)
    return name, version


def cleanup_leftovers(cfg: RunnerConfig) -> None:
    """Apaga bancos run_*, state_* (versões antigas do hub) e modelos pela metade de execuções interrompidas."""
    with cfg.admin_conn() as admin:
        for (db,) in admin.execute("""SELECT datname FROM pg_database WHERE datname LIKE 'run\\_%'
                                      OR datname LIKE 'state\\_%' OR datname LIKE 'main\\_%\\_b'""").fetchall():
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(db)))
            log.info("banco de teste esquecido apagado: %s", db)


# --- changelog montado na hora ---------------------------------------------

def _labels(scope: str) -> str:
    """Filtro de label de um banco (escopo `<cliente>:<ambiente>`): o dele e o compartilhado do ambiente."""
    return target_labels(*scope_parts(scope))


def db_scopes(hub: Connection, scope: str) -> list[str]:
    """Os bancos (escopos) em que uma migration do escopo é checada: o próprio banco, ou, para
    `whitelabel:<ambiente>`, cada banco ativo daquele ambiente."""
    if not is_shared(scope):
        return [scope]
    env = scope_parts(scope)[1]
    return [r["scope"] for r in hub.execute(
        """SELECT client || ':' || environment AS scope FROM target_databases
           WHERE is_active AND environment = %s ORDER BY client""", (env,)).fetchall()]


def _write_changelogs(hub: Connection, provider: GitProvider, job: dict | None, workdir: Path,
                      upto: int | None = None) -> tuple[str, str]:
    """Escreve os arquivos da `main` (na ordem do version_number, até `upto`) e o do PR. Devolve (master_main,
    master_pr). Sem `job`, só a `main` (master_pr fica igual ao master_main)."""
    main = hub.execute(
        """SELECT file_path, merge_commit_sha FROM migrations
           WHERE version_number IS NOT NULL AND version_number <= coalesce(%s, version_number)
           ORDER BY version_number""", (upto,)).fetchall()
    includes = []
    for m in main:
        (workdir / m["file_path"]).parent.mkdir(parents=True, exist_ok=True)
        (workdir / m["file_path"]).write_text(provider.read_file(m["merge_commit_sha"], m["file_path"]) + "\n")
        includes.append(m["file_path"])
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

def execute(cfg: RunnerConfig, hub: Connection, provider: GitProvider, job: dict,
            progress: Callable[[Outcome], None] | None = None) -> Outcome:
    """O check da migration. No escopo de um banco, contra a baseline dele. Em `whitelabel:<ambiente>`, contra a
    de cada banco do ambiente, um depois do outro. Cada passo leva o banco em `scope`; o log de cada banco começa com
    `## banco <escopo>`. `progress` recebe o resultado parcial quando um banco começa e quando termina."""
    scopes = db_scopes(hub, job["scope"])
    if not scopes:
        out = Outcome(error=f"InfraError: nenhum banco ativo no ambiente de {job['scope']}; cadastre um banco antes")
        out.step("preparar", FAILED, 0.0, out.error)
        return out
    dbs = [{"scope": s, "status": "waiting", "baseline": None} for s in scopes]
    outs: list[tuple[str, Outcome]] = []
    for i, scope in enumerate(scopes):
        dbs[i]["status"] = "running"
        if progress:
            progress(_combine(outs, dbs))
        database = f"run_{job['check_run_id']}" if len(scopes) == 1 else f"run_{job['check_run_id']}_{i}"
        o = _execute_one(cfg, hub, provider, job, scope, database)
        dbs[i].update(status=o.status(), baseline=o.baseline)
        outs.append((scope, o))
    return _combine(outs, dbs)


def _combine(outs: list[tuple[str, Outcome]], dbs: list[dict]) -> Outcome:
    """Junta os checks dos bancos num resultado só: cada passo com o banco em `scope`, o SQL do primeiro que gerou."""
    out = Outcome(databases=[dict(d) for d in dbs])
    for scope, o in outs:
        out.steps += [{**st, "scope": scope} for st in o.steps]
        out.log.append(f"## banco {scope} (baseline {o.baseline})")
        out.log += o.log
        out.generated_sql = out.generated_sql or o.generated_sql
        out.rollback_sql = out.rollback_sql or o.rollback_sql
        out.findings = out.findings or o.findings
        if o.schema_diff:
            out.schema_diff = (out.schema_diff + "\n\n" if out.schema_diff else "") + f"## {scope}\n{o.schema_diff}"
        if o.error:
            out.error = (out.error + " | " if out.error else "") + (f"{scope}: {o.error}" if len(dbs) > 1 else o.error)
    out.baseline = (outs[0][1].baseline if len(dbs) == 1 and outs
                    else ", ".join(f"{s}: {o.baseline}" for s, o in outs) or None)
    return out


def _execute_one(cfg: RunnerConfig, hub: Connection, provider: GitProvider, job: dict, scope: str,
                 database: str) -> Outcome:
    """O check num banco: copia o modelo dele (baseline + main até a vN), aplica, desfaz e reaplica."""
    out = Outcome()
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
                src = choose_baseline(cfg, hub, scope)
                out.baseline = src.name
                template, version = main_template(cfg, hub, provider, scope, src)
                out.log.append(f"### baseline: {out.baseline}\n### modelo: {template} (baseline + main até v{version})")
                master_main, master_pr = _write_changelogs(hub, provider, job, workdir)
                with cfg.admin_conn() as admin:
                    admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                        sql.Identifier(database), sql.Identifier(template)))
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
                    findings = lint_mod.lint(out.generated_sql, pg_version)
                    out.findings = [f.to_dict() for f in findings]
                    cmd = " ".join(lint_mod.squawk_command(out.generated_sql, pg_version))
                    lines = [f"[{f.level}] {f.rule}: {f.message}\n    {f.statement}" for f in findings]
                    out.log.append(f"### lint: {cmd} + regra irreversible ({len(findings)} achado(s), "
                                   f"{round(time.monotonic() - t_lint, 2)}s)\n" + ("\n".join(lines) or "nenhum achado"))
                except (lint_mod.SquawkError, psycopg.Error) as e:
                    out.error = f"{type(e).__name__}: {e}"
                    out.log.append(f"### lint: falhou\n{out.error}")
                    out.step("lint", FAILED, 0.0, out.error)
                    return out
                errors = [f for f in out.findings if f["level"] == lint_mod.ERROR]
                out.step("lint", FAILED if errors else PASSED, 0.0,
                         "; ".join(f["message"] for f in errors) or None)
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


def read_schema(cfg: RunnerConfig, database: str) -> tuple[dict[str, dict[str, Any]], dict[str, list]]:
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


def stale_scopes(hub: Connection) -> tuple[list[str], int]:
    """Escopos sem estado ou com estado de uma `main` diferente da atual, e a versão atual da `main`.
    Registrar uma baseline marca o estado com main_version = -1 (ver app/baselines.py)."""
    current = main_version(hub)
    rows = hub.execute(
        f"""SELECT s.scope FROM ({KNOWN_SCOPES}) s
            LEFT JOIN scope_schema ss ON ss.scope = s.scope
            WHERE ss.scope IS NULL OR ss.main_version <> %s
            ORDER BY s.scope LIKE 'whitelabel:%%', s.scope""", (current,)).fetchall()
    return [r["scope"] for r in rows], current


REFRESH_RETRY_SECONDS = 60.0
_REFRESH_FAILED: dict[str, float] = {}  # escopo → quando falhou; tenta de novo depois de REFRESH_RETRY_SECONDS


def refresh_scope_schema(cfg: RunnerConfig, hub: Connection, provider: GitProvider) -> bool:
    """Com a fila vazia: monta (ou reaproveita) o modelo de um escopo desatualizado e lê o schema dele.
    Devolve False se não havia nada para refazer. Erros ficam no log; a próxima volta tenta de novo."""
    scopes, _ = stale_scopes(hub)
    now = time.monotonic()
    scopes = [s for s in scopes if now - _REFRESH_FAILED.get(s, -REFRESH_RETRY_SECONDS) >= REFRESH_RETRY_SECONDS]
    if not scopes:
        return False
    scope = scopes[0]
    if is_shared(scope):
        return _refresh_shared(hub, scope)
    try:
        src = choose_baseline(cfg, hub, scope)
        template, version = main_template(cfg, hub, provider, scope, src)
        columns, objects = read_schema(cfg, template)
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


def shared_schema(rows: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, list]]:
    """O que todos os bancos têm em comum (colunas, índices, FKs e sequences com o mesmo nome): o schema do escopo
    compartilhado. Uma migration `whitelabel:<ambiente>` roda em todos, então o modo guiado mostra só isso."""
    first, rest = rows[0], rows[1:]
    columns = {k: v for k, v in first["columns"].items() if all(k in r["columns"] for r in rest)}

    def common(kind: str) -> list:
        key = (lambda o: o) if kind == "sequences" else (lambda o: (o["schema"], o["table"], o["name"]))
        others = [{key(o) for o in r["objects"].get(kind, [])} for r in rest]
        return [o for o in first["objects"].get(kind, []) if all(key(o) in other for other in others)]
    return columns, {k: common(k) for k in ("indexes", "foreign_keys", "sequences")}


def _refresh_shared(hub: Connection, scope: str) -> bool:
    """Schema do compartilhado = o comum aos bancos do ambiente; espera todos estarem lidos na versão atual."""
    env = scope_parts(scope)[1]
    current = main_version(hub)
    rows = hub.execute(
        """SELECT s.scope, s.main_version, s.columns, s.objects FROM target_databases t
           LEFT JOIN scope_schema s ON s.scope = t.client || ':' || t.environment
           WHERE t.is_active AND t.environment = %s ORDER BY t.client""", (env,)).fetchall()
    if not rows or any(r["main_version"] != current for r in rows):
        return False                      # algum banco ainda não foi lido: o compartilhado espera
    columns, objects = shared_schema(rows)
    hub.execute(
        """INSERT INTO scope_schema (scope, main_version, baseline, columns, objects, taken_at)
           VALUES (%s, %s, %s, %s, %s, now())
           ON CONFLICT (scope) DO UPDATE SET main_version = EXCLUDED.main_version,
             baseline = EXCLUDED.baseline, columns = EXCLUDED.columns, objects = EXCLUDED.objects, taken_at = now()""",
        (scope, current, f"comum a {len(rows)} banco(s): {', '.join(r['scope'] for r in rows)}", Jsonb(columns),
         Jsonb(objects)))
    log.info("estado do escopo %s: o comum a %s banco(s), %s colunas", scope, len(rows), len(columns))
    return True


def _last_error(output: str) -> str:
    lines = [l for l in output.splitlines() if "ERROR" in l or "Error" in l or "ERRO" in l]
    return (lines[-1] if lines else output[-500:]).strip()[:1000]


# --- fila e registro -------------------------------------------------------

PICK = """
    SELECT cr.id AS check_run_id, m.id AS migration_id, m.request_id, m.commit_sha, m.file_path,
           m.changeset_id, m.scope
    FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
    WHERE cr.status = 'queued' {only}
    ORDER BY cr.created_at, cr.id
    LIMIT 1
    FOR UPDATE OF cr SKIP LOCKED
"""


def _reason(outcome: Outcome) -> str:
    many = len(outcome.databases) > 1
    parts = [f"{s['scope'] + ' · ' if many else ''}{s['name']}: {s['detail'] or 'falhou'}" for s in outcome.failed_steps()]
    return "Checks reprovaram. " + " | ".join(parts)


def run_check_one(hub: Connection, provider: GitProvider, cfg: RunnerConfig,
                  only_check_run_id: int | None = None) -> bool:
    """Roda o próximo check da fila. Devolve False se a fila está vazia. `hub` em autocommit."""
    with hub.transaction():
        only = "AND cr.id = %s" if only_check_run_id is not None else ""
        job = hub.execute(PICK.format(only=only), (only_check_run_id,) if only else ()).fetchone()
        if job is None:
            return False
        hub.execute("UPDATE check_runs SET status = 'running', started_at = now() WHERE id = %s",
                    (job["check_run_id"],))
        # O runner pegou: a requisição sai de awaiting_checks para checking (só se é o commit mais recente).
        hub.execute("""UPDATE requests SET status = 'checking', updated_at = now()
                       WHERE id = %s AND status = 'awaiting_checks'
                         AND %s = (SELECT max(id) FROM migrations WHERE request_id = %s)""",
                    (job["request_id"], job["migration_id"], job["request_id"]))

    log.info("check %s (requisição %s, commit %s)", job["check_run_id"], job["request_id"], job["commit_sha"][:12])
    try:
        def progress(partial: Outcome) -> None:  # a tela mostra em que banco o check está
            hub.execute("UPDATE check_runs SET result = %s, log = %s WHERE id = %s AND status = 'running'",
                        (Jsonb(partial.result()), "\n\n".join(partial.log)[-LOG_LIMIT:], job["check_run_id"]))
        outcome = execute(cfg, hub, provider, job, progress)
    except Exception as e:  # qualquer coisa inesperada é problema do hub
        outcome = Outcome(error=f"{type(e).__name__}: {e}")
        log.exception("erro inesperado no check %s", job["check_run_id"])
    status = outcome.status()

    with hub.transaction():
        hub.execute(
            """UPDATE check_runs SET status = %s, result = %s, log = %s, finished_at = now() WHERE id = %s""",
            (status, Jsonb(outcome.result()), "\n\n".join(outcome.log)[-LOG_LIMIT:], job["check_run_id"]))
        latest = hub.execute("SELECT max(id) AS id FROM migrations WHERE request_id = %s",
                             (job["request_id"],)).fetchone()["id"] == job["migration_id"]
        if latest and status == "failed":
            hub.execute(
                """INSERT INTO decisions (migration_id, decision, origin, check_run_id, reason)
                   VALUES (%s, 'rejected', 'automatic', %s, %s)""",
                (job["migration_id"], job["check_run_id"], _reason(outcome)[:4000]))
            hub.execute("UPDATE requests SET status = 'rejected', updated_at = now() "
                        "WHERE id = %s AND status IN ('awaiting_checks', 'checking')", (job["request_id"],))
        elif latest and status == "succeeded":
            hub.execute("UPDATE requests SET status = 'awaiting_dba', updated_at = now() "
                        "WHERE id = %s AND status IN ('awaiting_checks', 'checking')", (job["request_id"],))
        elif latest and status == "error":
            # Problema do hub: sem decisão. Volta a esperar um check (o DBA usa o "testar agora").
            hub.execute("UPDATE requests SET status = 'awaiting_checks', updated_at = now() "
                        "WHERE id = %s AND status = 'checking'", (job["request_id"],))
    log.info("check %s terminou: %s", job["check_run_id"], status)
    return True
