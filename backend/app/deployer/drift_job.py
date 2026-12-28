"""Drift: o schema do banco de destino comparado com o que ele deveria ter, e a volta testada numa cópia.

Uma comparação (`drift.drift_checks`, uma linha por vez) roda no deployer, quando a fila de deploys está vazia:
1. esperado: um banco modelo no check-db com a v0 do escopo do banco + só as versões aplicadas nele
   (`drift_t<banco>_<v0>_<versões>`, montado uma vez e reaproveitado enquanto nada muda);
   Escopo sem v0 (o checker cairia na baseline padrão de desenvolvimento) não é comparado: fica `skipped`.
2. foto: `pg_dump --schema-only` do banco de destino (só leitura), sem o schema `auditoria` e sem event triggers;
3. `drift.compare` → itens; sem itens, `ok`;
4. `drift.script` → SQL de volta; a foto é restaurada numa cópia descartável no check-db, o SQL roda nela e o
   catálogo da cópia é comparado com o do esperado (`schema_catalog`);
5. cor: `yellow` se a cópia ficou igual e a volta não perde dados; senão `red`, com os motivos.
6. no amarelo, abre a correção do banco (`drift.drift_fixes`); um DBA aprova e `fix_one` compara de novo, roda o SQL
   no banco (se ainda for o mesmo) e compara depois.

Perde dados (vermelho): a tabela ou coluna sumiu do banco (a volta recria vazia), a volta apaga uma tabela ou coluna
que tem dados no banco, ou a volta muda o tipo de uma coluna e algum valor não sobrevive (cortado, arredondado, sem a
hora). Conferido no banco com SELECT só leitura. Nada roda no banco de destino além disso.

Também vermelho quando a volta falharia no banco por causa do que está lá, o que a cópia (sem dados) não mostra: linhas
que não passam no NOT NULL, UNIQUE, CHECK ou FK que voltam, e função usada por um event trigger.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

import psycopg
from psycopg import Connection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .. import alerts, drift, heartbeat, lint_rules, schema_catalog
from ..drift_keep import keep_request
from ..git import GitProvider
from ..checker import lint as lint_mod
from ..checker import schema
from ..checker.run import DEFAULT_BASELINE, BaselineSource, CheckerConfig, build_template, choose_baseline
from . import targets
from .run import LOCK, LOG_LIMIT, UNLOCK, redact

log = logging.getLogger("hub.drift")

IGNORE_SCHEMAS = ("auditoria",)          # auditoria de DDL por event trigger: não é do schema da aplicação
IGNORE = [p for s in IGNORE_SCHEMAS for p in (s, f"{s}.*")]
MAX_DIFFS = 20


def interval_hours() -> float:
    """De quanto em quanto tempo cada banco é comparado sozinho (HUB_DRIFT_INTERVAL_HOURS, padrão 24; 0 desliga)."""
    return float(os.environ.get("HUB_DRIFT_INTERVAL_HOURS", "24"))


def checker_config() -> CheckerConfig | None:
    """A conexão com o check-db, onde ficam o esperado e a cópia. Sem HUB_CHECK_DB_PASSWORD, o drift fica desligado."""
    if not os.environ.get("HUB_CHECK_DB_PASSWORD"):
        return None
    return CheckerConfig.from_env()


@dataclass
class Outcome:
    color: str | None = None              # ok | yellow | red
    skipped: bool = False                 # o escopo não tem v0: não dá para dizer o que é o esperado
    versions: list[int] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)
    script_sql: str = ""
    reasons: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)


# --- fila ------------------------------------------------------------------

ENQUEUE_DUE = """
    INSERT INTO drift_checks (target_database_id)
    SELECT t.id FROM target_databases t
    WHERE t.is_active
      AND NOT EXISTS (SELECT 1 FROM drift_checks c WHERE c.target_database_id = t.id
                      AND (c.status IN ('queued', 'running') OR c.created_at > now() - make_interval(secs => %s)))
    ON CONFLICT DO NOTHING
"""

PICK = """
    SELECT c.id, c.target_database_id, t.client, t.environment, t.connection_ref, t.host, t.port, t.dbname,
           t.username, t.password_enc
    FROM drift_checks c JOIN target_databases t ON t.id = c.target_database_id
    WHERE c.status = 'queued'
      AND NOT EXISTS (SELECT 1 FROM deployments d WHERE d.target_database_id = c.target_database_id
                      AND d.status IN ('queued', 'running'))
    ORDER BY c.id
    LIMIT 1
    FOR UPDATE OF c SKIP LOCKED
"""


def enqueue_due(hub: Connection, hours: float) -> int:
    """Põe na fila os bancos ativos sem comparação nas últimas `hours` horas. Devolve quantos entraram."""
    if hours <= 0:
        return 0
    return hub.execute(ENQUEUE_DUE, (hours * 3600,)).rowcount


def recover_interrupted(hub: Connection) -> int:
    """Na subida: comparação (ou correção) `running` sem ninguém no lock do banco morreu no meio: vira `error`
    (a correção, `failed`)."""
    count = 0
    for r in hub.execute("""SELECT id, target_database_id, 'check' AS what FROM drift_checks WHERE status = 'running'
                            UNION ALL
                            SELECT id, target_database_id, 'fix' FROM drift_fixes WHERE status = 'running'""").fetchall():
        if not hub.execute(LOCK, (r["target_database_id"],)).fetchone()["ok"]:
            continue
        try:
            with hub.transaction():
                if r["what"] == "fix":
                    hub.execute("""UPDATE drift_fixes SET status = 'failed', finished_at = now(),
                                          reason = 'o deployer parou no meio da correção: confira o banco'
                                   WHERE id = %s AND status = 'running'""", (r["id"],))
                    alerts.emit(hub, "drift.fix_failed", target_database_id=r["target_database_id"],
                                drift_fix_id=r["id"])
                else:
                    hub.execute("""UPDATE drift_checks SET status = 'error', finished_at = now(),
                                          log = coalesce(log || E'\n\n', '') || 'O deployer parou no meio desta comparação.'
                                   WHERE id = %s AND status = 'running'""", (r["id"],))
                    alerts.emit(hub, "drift.error", target_database_id=r["target_database_id"],
                                drift_check_id=r["id"])
            count += 1
        finally:
            hub.execute(UNLOCK, (r["target_database_id"],))
    return count


def check_one(hub: Connection, provider: GitProvider, rcfg: CheckerConfig) -> bool:
    """Roda a próxima comparação da fila. Devolve False se não havia nada. `hub` em autocommit."""
    with hub.transaction():
        job = hub.execute(PICK).fetchone()
        if job is None:
            return False
        if not hub.execute(LOCK, (job["target_database_id"],)).fetchone()["ok"]:
            return False  # um deploy está neste banco
        hub.execute("UPDATE drift_checks SET status = 'running', started_at = now() WHERE id = %s", (job["id"],))
    heartbeat.doing("drift_check", drift_check_id=job["id"], target_database_id=job["target_database_id"])
    log.info("drift %s: banco %s", job["id"], job["target_database_id"])
    out = Outcome()
    secrets: list[str] = []
    try:
        target = targets.for_row(job)
        secrets.append(target.password)
        run(hub, provider, rcfg, job, target, out)
    except Exception as e:
        out.color = None
        out.log.append(f"Erro do hub: {type(e).__name__}: {e}")
        log.warning("drift %s: %s", job["id"], type(e).__name__)
    text = redact("\n\n".join(out.log), secrets)[-LOG_LIMIT:]
    try:
        with hub.transaction():
            hub.execute("""UPDATE drift_checks SET status = %s, color = %s, expected_versions = %s, items = %s,
                                  script_sql = %s, reasons = %s, log = %s, finished_at = now() WHERE id = %s""",
                        (_status(out), out.color, out.versions, Jsonb(out.items),
                         out.script_sql or None, Jsonb(out.reasons), text, job["id"]))
            emit_check(hub, job["target_database_id"], job["id"], out)
            sync_fix(hub, job["target_database_id"], job["id"], out)
    finally:
        hub.execute(UNLOCK, (job["target_database_id"],))
    log.info("drift %s terminou: %s", job["id"], "skipped" if out.skipped else out.color or "error")
    return True


# --- correção (amarelo) ----------------------------------------------------

def _status(out: Outcome) -> str:
    return "skipped" if out.skipped else "done" if out.color else "error"


def emit_check(hub: Connection, target_database_id: int, check_id: int, out: Outcome) -> None:
    """Alerta da comparação, só quando o resultado muda em relação à anterior do banco: drift novo (ou que mudou de
    cor) e a primeira de uma sequência de comparações com erro. Comparar de novo sem mudança não repete o aviso."""
    status = _status(out)
    if status == "skipped" or (status == "done" and out.color not in ("yellow", "red")):
        return
    prev = hub.execute("""SELECT status, color FROM drift_checks WHERE target_database_id = %s AND id < %s
                            AND status IN ('done', 'error') ORDER BY id DESC LIMIT 1""",
                       (target_database_id, check_id)).fetchone()
    if status == "error":
        if not prev or prev["status"] != "error":
            alerts.emit(hub, "drift.error", target_database_id=target_database_id, drift_check_id=check_id)
    elif not prev or prev["status"] != "done" or prev["color"] != out.color:
        alerts.emit(hub, "drift.detected", target_database_id=target_database_id, drift_check_id=check_id)


def fix_lint(sql_text: str, config: lint_rules.LintConfig = lint_mod.FACTORY) -> list[dict[str, Any]]:
    """O lint do checker no SQL da correção. A cópia que testou a volta não tem dados: é o lint que avisa do custo no
    banco real (lock, reescrita da tabela, índice sem CONCURRENTLY). Sem a regra `irreversible`: os DROP da
    correção são do que sobrou no banco, e a regra de perda de dados já conferiu que ali não há dados. Também
    sem as regras da casa: a correção só recria o que o hub já tinha aceitado."""
    try:
        found = lint_mod.lint(sql_text, config=lint_rules.LintConfig(config.changed))
    except lint_mod.SquawkError as e:
        return [{"rule": "lint", "level": lint_mod.WARNING, "message": f"o lint não rodou: {e}", "statement": ""}]
    return [f.to_dict() for f in found if f.rule != "irreversible"]


def sync_fix(hub: Connection, target_database_id: int, check_id: int, out: Outcome) -> None:
    """Depois de uma comparação: no amarelo abre a correção do banco (ou troca a que espera o DBA, se o SQL mudou);
    sem drift, vermelho ou sem v0, a correção que esperava o DBA deixa de valer. Aprovada ou rodando não muda."""
    if _status(out) == "error":
        return
    waiting = hub.execute("""SELECT id, script_sql FROM drift_fixes WHERE target_database_id = %s
                             AND status = 'awaiting_dba'""", (target_database_id,)).fetchone()
    kept = keep_request(hub, target_database_id)
    if out.color == "yellow" and not kept and waiting and waiting["script_sql"] == out.script_sql:
        return
    if waiting:
        why = f"o drift está sendo mantido pela requisição #{kept['id']}" if kept else {"yellow": "o drift mudou: a comparação #{c} abriu outra correção",
               "ok": "o banco voltou ao esperado (comparação #{c})",
               "red": "a comparação #{c} deu vermelho: a volta não é mais automática"}.get(
                   out.color or "", "a comparação #{c} não comparou (escopo sem v0)").format(c=check_id)
        hub.execute("""UPDATE drift_fixes SET status = 'superseded', reason = %s, finished_at = now()
                       WHERE id = %s""", (why, waiting["id"]))
    if out.color == "yellow" and not kept:   # mantido: a correção desfaria o que a requisição oficializa
        fix = hub.execute("""INSERT INTO drift_fixes (target_database_id, drift_check_id, script_sql, lint)
                             VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id""",
                          (target_database_id, check_id, out.script_sql,
                           Jsonb(fix_lint(out.script_sql, lint_rules.load(hub))))).fetchone()
        if fix:
            alerts.emit(hub, "drift.fix_proposed", target_database_id=target_database_id, drift_check_id=check_id,
                        drift_fix_id=fix["id"])


PICK_FIX = """
    SELECT f.id AS fix_id, f.script_sql AS fix_sql, f.decided_by, f.target_database_id, t.client, t.environment,
           t.connection_ref, t.host, t.port, t.dbname, t.username, t.password_enc
    FROM drift_fixes f JOIN target_databases t ON t.id = f.target_database_id
    WHERE f.status = 'approved'
      AND NOT EXISTS (SELECT 1 FROM deployments d WHERE d.target_database_id = f.target_database_id
                      AND d.status IN ('queued', 'running'))
    ORDER BY f.id
    LIMIT 1
    FOR UPDATE OF f SKIP LOCKED
"""


def apply_sql(target: targets.Target, text: str, timeout: int, lock_timeout: str) -> tuple[bool, str]:
    """Roda o SQL no banco de destino com psql: numa transação só (sem CONCURRENTLY), parando no primeiro erro."""
    single = [] if "CONCURRENTLY" in text.upper() else ["-1"]
    r = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", *single, "-h", target.host, "-p",
                        str(target.port), "-U", target.user, "-d", target.database],
                       input=text, text=True, capture_output=True, timeout=timeout,
                       env={**os.environ, "PGPASSWORD": target.password, "PGAPPNAME": "hub-deployer",
                            "PGOPTIONS": f"-c lock_timeout={lock_timeout}"})
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def _record_check(hub: Connection, target_database_id: int, requested_by: int | None, out: Outcome,
                  text: str) -> int:
    """Grava uma comparação feita fora da fila (a de depois da correção), para a tela mostrar o resultado."""
    return hub.execute(
        """INSERT INTO drift_checks (target_database_id, requested_by, status, color, expected_versions, items,
                                     script_sql, reasons, log, started_at, finished_at)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now(), now()) RETURNING id""",
        (target_database_id, requested_by, _status(out), out.color, out.versions, Jsonb(out.items),
         out.script_sql or None, Jsonb(out.reasons), text)).fetchone()["id"]


def fix_one(hub: Connection, provider: GitProvider, rcfg: CheckerConfig, timeout: int = 300,
            lock_timeout: str = "10s") -> bool:
    """Roda a próxima correção aprovada: compara de novo, roda o SQL se ele ainda for o mesmo e compara depois.
    Devolve False se não havia nada. `hub` em autocommit."""
    with hub.transaction():
        job = hub.execute(PICK_FIX).fetchone()
        if job is None:
            return False
        if not hub.execute(LOCK, (job["target_database_id"],)).fetchone()["ok"]:
            return False
        hub.execute("UPDATE drift_fixes SET status = 'running', started_at = now() WHERE id = %s", (job["fix_id"],))
    heartbeat.doing("drift_fix", drift_fix_id=job["fix_id"], target_database_id=job["target_database_id"])
    log.info("correção de drift %s: banco %s", job["fix_id"], job["target_database_id"])
    job = {**job, "id": f"c{job['fix_id']}"}
    lines: list[str] = []
    secrets: list[str] = []
    status, reason = "failed", None
    try:
        target = targets.for_row(job)
        secrets.append(target.password)
        before = Outcome()
        run(hub, provider, rcfg, job, target, before)
        lines += ["### antes: comparação de novo", *before.log]
        if before.color != "yellow" or before.script_sql != job["fix_sql"]:
            status = "superseded"
            reason = ("o banco já está no esperado" if before.color == "ok" else
                      f"o drift mudou desde a aprovação (agora: {before.color or _status(before)}); a próxima "
                      "comparação abre outra correção se ainda der amarelo")
            lines.append(f"Não rodou: {reason}.")
        else:
            ok, output = apply_sql(target, job["fix_sql"], timeout, lock_timeout)
            lines += ["### SQL de volta no banco", job["fix_sql"], output or "(sem saída)"]
            if not ok:
                lines.append("O SQL falhou: nada ficou aplicado (transação desfeita)."
                             if "CONCURRENTLY" not in job["fix_sql"].upper() else
                             "O SQL falhou: confira o banco, parte pode ter ficado aplicada (CONCURRENTLY).")
            after = Outcome()
            run(hub, provider, rcfg, job, target, after)
            lines += ["### depois: comparação", *after.log]
            text = redact("\n".join(after.log), secrets)[-LOG_LIMIT:]
            check_id = _record_check(hub, job["target_database_id"], job["decided_by"], after, text)
            if ok and after.color == "ok":
                status = "applied"
                lines.append(f"O banco voltou ao esperado (comparação #{check_id}).")
            else:
                reason = f"depois da correção o banco não ficou no esperado (comparação #{check_id})"
                lines.append(reason)
    except Exception as e:
        lines.append(f"Erro do hub: {type(e).__name__}: {e}")
        log.warning("correção de drift %s: %s", job["fix_id"], type(e).__name__)
    try:
        with hub.transaction():
            hub.execute("""UPDATE drift_fixes SET status = %s, reason = coalesce(%s, reason), log = %s,
                                  finished_at = now() WHERE id = %s""",
                        (status, reason, redact("\n\n".join(lines), secrets)[-LOG_LIMIT:], job["fix_id"]))
            if status in ("applied", "failed"):
                alerts.emit(hub, f"drift.fix_{status}", target_database_id=job["target_database_id"],
                            drift_fix_id=job["fix_id"], actor_id=job["decided_by"])
    finally:
        hub.execute(UNLOCK, (job["target_database_id"],))
    log.info("correção de drift %s terminou: %s", job["fix_id"], status)
    return True


# --- comparação ------------------------------------------------------------

def applied_versions(hub: Connection, target_database_id: int) -> list[int]:
    return [r["version_number"] for r in hub.execute(
        """SELECT version_number FROM applied_migrations WHERE target_database_id = %s AND version_number IS NOT NULL
           ORDER BY version_number""", (target_database_id,)).fetchall()]


def has_v0(src: BaselineSource) -> bool:
    """O escopo tem v0 própria (registrada ou o arquivo dele na pasta de transição). Sem ela, o checker cai na
    baseline padrão de desenvolvimento (HUB_BASELINE_FILE), que não diz nada sobre o banco: comparar daria drift falso."""
    return src.name != DEFAULT_BASELINE


def expected_template(hub: Connection, provider: GitProvider, rcfg: CheckerConfig, target_database_id: int,
                      client: str, versions: list[int], src: BaselineSource) -> str:
    tag = hashlib.sha1(",".join(map(str, versions)).encode()).hexdigest()[:8]
    prefix = f"drift_t{target_database_id}_"
    return build_template(rcfg, hub, provider, client, src, prefix, f"{prefix}{src.digest[:10]}_{tag}",
                          versions=versions)


_EVENT_TRIGGER = re.compile(r"^(CREATE|ALTER|COMMENT ON) EVENT TRIGGER\b.*?;\s*$", re.M | re.S)


def strip_event_triggers(dump: str) -> str:
    """Tira os event triggers do dump (a auditoria de DDL): não são de schema e apontam para o schema `auditoria`."""
    return _EVENT_TRIGGER.sub("", dump)


def _psql(rcfg: CheckerConfig, db: str, text: str) -> tuple[bool, str]:
    r = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", rcfg.check_host, "-p",
                        str(rcfg.check_port), "-U", rcfg.check_user, "-d", db],
                       input=text, text=True, capture_output=True, timeout=rcfg.step_timeout * 5,
                       env={**os.environ, "PGPASSWORD": rcfg.check_password})
    return r.returncode == 0, r.stderr.strip()


def _catalog(rcfg: CheckerConfig, db: str) -> schema_catalog.Snapshot:
    with psycopg.connect(host=rcfg.check_host, port=rcfg.check_port, user=rcfg.check_user,
                         password=rcfg.check_password, dbname=db, row_factory=dict_row) as c:
        snap = schema_catalog.snapshot(c)
    return {k: v for k, v in snap.items() if not any(k[1] == s or k[1].startswith(f"{s}.") for s in IGNORE_SCHEMAS)}


_NAME = r'(?:"(?:[^"]|"")*"|[^\s;."]+)'
_QUALIFIED = rf"{_NAME}(?:\.{_NAME})?"
_DROP_TABLE = re.compile(rf"^DROP TABLE (?:IF EXISTS )?({_QUALIFIED})", re.M)
_DROP_COLUMN = re.compile(rf"^ALTER TABLE (?:ONLY )?({_QUALIFIED}) DROP COLUMN (?:IF EXISTS )?({_NAME})", re.M)
_ADD_COLUMN = re.compile(rf"^ALTER TABLE (?:ONLY )?({_QUALIFIED}) ADD COLUMN ({_NAME})", re.M)
_ALTER_TYPE = re.compile(rf"^ALTER TABLE (?:ONLY )?({_NAME}\.{_NAME}) ALTER COLUMN ({_NAME}) TYPE (.+?) USING .+;$", re.M)


def _read_only(target: targets.Target) -> Connection:
    """O banco de destino só para SELECT. search_path vazio: nomes e tipos vêm com o schema, como o pg_dump escreve."""
    return psycopg.connect(host=target.host, port=target.port, dbname=target.database, user=target.user,
                           password=target.password, connect_timeout=10, autocommit=True,
                           options="-c default_transaction_read_only=on -c statement_timeout=10000 -c search_path=")


def data_loss(items: list[drift.Item], target: targets.Target) -> list[str]:
    """Os motivos de vermelho por perda de dados (lista vazia: a volta não perde nada)."""
    reasons = []
    for it in items:
        if it.kind == "missing" and it.object_type == "TABLE":
            reasons.append(f"a tabela {it.object_key} foi apagada no banco: a volta recria vazia, os dados se perderam")
        for table, col in _ADD_COLUMN.findall(it.revert_sql or ""):
            if it.kind != "missing":
                reasons.append(f"a coluna {table}.{col} foi apagada no banco: a volta recria vazia")
    drops = [(it, t, None) for it in items for t in _DROP_TABLE.findall(it.revert_sql or "")]
    drops += [(it, t, c) for it in items for t, c in _DROP_COLUMN.findall(it.revert_sql or "")]
    casts = [m for it in items for m in _ALTER_TYPE.findall(it.revert_sql or "")]
    if not drops and not casts:
        return reasons
    with _read_only(target) as conn:
        for _, table, col in drops:
            what = f"{table}.{col}" if col else table
            query = (f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {col} IS NOT NULL)" if col
                     else f"SELECT EXISTS (SELECT 1 FROM {table})")
            try:
                has_rows = conn.execute(sql.SQL(query)).fetchone()[0]  # nomes vêm do catálogo do banco, já citados
            except psycopg.Error as e:
                reasons.append(f"não deu para conferir se {what} tem dados ({type(e).__name__})")
                continue
            if has_rows:
                reasons.append(f"a volta apaga {'a coluna' if col else 'a tabela'} {what}, que tem dados no banco")
        for table, col, new_type in casts:
            why = _lossy_cast(conn, table, col, new_type)
            if why:
                reasons.append(why)
    return reasons


def _lossy_cast(conn: Connection, table: str, col: str, new_type: str) -> str | None:
    """O motivo de vermelho se algum valor de `table.col` não sobrevive à mudança para `new_type`: convertido e
    convertido de volta para o tipo que está no banco, tem que dar o mesmo texto. None: nenhum valor muda."""
    what = f"{table}.{col}"
    try:
        current = conn.execute("""SELECT format_type(atttypid, atttypmod) FROM pg_attribute
                                  WHERE attrelid = %s::regclass AND quote_ident(attname) = %s""",
                               (table, col)).fetchone()[0]
        query = (f"SELECT EXISTS (SELECT 1 FROM {table} "
                 f"WHERE (({col}::{new_type})::{current})::text IS DISTINCT FROM {col}::text)")
        changes = conn.execute(sql.SQL(query)).fetchone()[0]   # nomes e tipos vêm do catálogo, já citados
    except (psycopg.Error, TypeError) as e:                   # TypeError: a coluna não está no banco com esse nome
        return f"não deu para conferir se a mudança de tipo de {what} altera dados ({type(e).__name__})"
    return f"a volta muda o tipo de {what} para {new_type} e altera dados que estão no banco" if changes else None


_TABLE = rf"{_NAME}\.{_NAME}"
_SET_NOT_NULL = re.compile(rf"^ALTER TABLE (?:ONLY )?({_TABLE}) ALTER COLUMN ({_NAME}) SET NOT NULL;$", re.M)
_ADD_CONSTRAINT = re.compile(rf"^ALTER TABLE (?:ONLY )?({_TABLE})\s+ADD CONSTRAINT ({_NAME}) (.+?);$", re.M | re.S)
_UNIQUE_INDEX = re.compile(rf"^CREATE UNIQUE INDEX ({_NAME}) ON (?:ONLY )?({_TABLE}) USING \w+ (\(.+);$", re.M)
_FOREIGN_KEY = re.compile(rf"^FOREIGN KEY \(([^)]*)\) REFERENCES ({_TABLE})\(([^)]*)\)")
_UNIQUE = re.compile(r"^(PRIMARY KEY|UNIQUE)( NULLS NOT DISTINCT)? (\(.+)", re.S)
_DROP_NO_ARGS = re.compile(rf"^DROP FUNCTION ({_TABLE}\(\));$", re.M)
_RENAME_TABLE = re.compile(rf"^ALTER TABLE ({_TABLE}) RENAME TO ({_NAME});$")


def _parens(text: str) -> tuple[str, str]:
    """(o que está dentro do primeiro parêntese de `text`, o que vem depois dele). `text` começa com "("."""
    depth, quote = 0, False
    for i, ch in enumerate(text):
        if ch == "'":
            quote = not quote
        elif not quote and ch == "(":
            depth += 1
        elif not quote and ch == ")":
            depth -= 1
            if depth == 0:
                return text[1:i], text[i + 1:]
    raise ValueError(text)


def _duplicates(table: str, exprs: list[str], where: str = "", nulls_distinct: bool = True) -> str:
    conds = [f"({e}) IS NOT NULL" for e in exprs] if nulls_distinct else []
    conds += [where] if where else []
    return (f"SELECT 1 FROM {table}" + (f" WHERE {' AND '.join(conds)}" if conds else "")
            + f" GROUP BY {', '.join(exprs)} HAVING count(*) > 1")


def _violations(sql_text: str, now, col) -> list[tuple[list[str], str, str]]:
    """Do SQL de volta de uma tabela: (tabelas que a conferência lê, o que volta, SELECT das linhas que o impedem).
    A volta usa os nomes do esperado; `now(tabela)` e `col(tabela, texto)` trocam pelos que o banco tem hoje."""
    out = []
    for table, column in _SET_NOT_NULL.findall(sql_text):
        out.append(([now(table)], f"o NOT NULL de {table}.{column}",
                    f"SELECT 1 FROM {now(table)} WHERE {col(table, column)} IS NULL"))
    for table, name, body in _ADD_CONSTRAINT.findall(sql_text):
        t, body = now(table), body.strip()
        what = f"a constraint {name} de {table}"
        if body.endswith("NOT VALID"):                 # não confere as linhas que já existem
            continue
        if body.startswith("CHECK "):
            expr, _ = _parens(body[len("CHECK "):])
            out.append(([t], what, f"SELECT 1 FROM {t} WHERE ({col(table, expr)}) IS FALSE"))
        elif fk := _FOREIGN_KEY.match(body):
            parent = now(fk[2])
            cols = [col(table, c) for c in drift._split_top(fk[1])]
            refs = [col(fk[2], r) for r in drift._split_top(fk[3])]
            filled = " AND ".join(f"c.{c} IS NOT NULL" for c in cols)
            joined = " AND ".join(f"p.{r} = c.{c}" for c, r in zip(cols, refs))
            out.append(([t, parent], what, f"SELECT 1 FROM {t} c WHERE {filled} "
                                           f"AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {joined})"))
        elif u := _UNIQUE.match(body):
            exprs = [col(table, e) for e in drift._split_top(_parens(u[3])[0])]
            out.append(([t], what, _duplicates(t, exprs, nulls_distinct=not u[2])))
            if u[1] == "PRIMARY KEY":
                nulls = " OR ".join(f"{e} IS NULL" for e in exprs)
                out.append(([t], what, f"SELECT 1 FROM {t} WHERE {nulls}"))
    for name, table, body in _UNIQUE_INDEX.findall(sql_text):
        t = now(table)
        cols, rest = _parens(body)
        exprs = [col(table, e) for e in drift._split_top(cols)]
        where = col(table, rest.partition(" WHERE ")[2])
        out.append(([t], f"o índice único {name} de {table}",
                    _duplicates(t, exprs, where, "NULLS NOT DISTINCT" not in rest)))
    return out


def data_blockers(items: list[drift.Item], target: targets.Target) -> list[str]:
    """Os motivos de vermelho porque a volta falharia no banco (lista vazia: nada lá impede). A cópia que testa a volta
    não tem dados nem os event triggers, então isso só se descobre lendo o banco."""
    renamed = {f"{m[1].split('.')[0]}.{m[2]}": m[1] for it in items if it.kind == "renamed"
               if (m := _RENAME_TABLE.match(it.revert_sql or ""))}        # {nome no esperado: nome no banco}
    now = lambda t: renamed.get(t, t)
    columns = {it.object_key: dict(r.split(" → ") for r in it.renamed)      # {nome no esperado: nome no banco}
               for it in items if it.kind != "renamed" and it.renamed}
    col = lambda t, text: drift._sub_names(text, columns.get(t, {}))
    tables = [it.revert_sql for it in items if it.object_type == "TABLE" and it.revert_sql]
    functions = [f for it in items for f in _DROP_NO_ARGS.findall(it.revert_sql or "")]
    reasons: list[str] = []
    if not tables and not functions:
        return reasons
    with _read_only(target) as conn:
        for function in functions:
            used = conn.execute("SELECT evtname FROM pg_event_trigger WHERE evtfoid = to_regprocedure(%s)",
                                (function,)).fetchone()
            if used:
                reasons.append(f"a volta apaga a função {function}, usada pelo event trigger {used[0]}")
        for text in tables:
            try:
                checks = _violations(text, now, col)
            except ValueError:
                reasons.append("não deu para ler as constraints que a volta recria")
                continue
            for read, what, query in checks:
                try:   # tabela que a volta cria não existe no banco: nasce vazia, nada impede
                    if any(conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is None for t in read):
                        continue
                    found = conn.execute(sql.SQL(f"SELECT EXISTS ({query})")).fetchone()[0]
                except psycopg.Error as e:
                    reasons.append(f"não deu para conferir {what} nos dados do banco ({type(e).__name__})")
                    continue
                if found:
                    reasons.append(f"a volta recria {what}, e há linhas no banco que não passam")
    return list(dict.fromkeys(reasons))


def _item(it: drift.Item) -> dict[str, Any]:
    d = asdict(it)
    # accept_sql: o que leva o esperado até o banco, usado no "Manter no banco".
    return {k: d[k] for k in ("object_key", "object_type", "kind", "photo_ddl", "expected_ddl", "revert_sql",
                              "accept_sql", "renamed", "cascade")}


def run(hub: Connection, provider: GitProvider, rcfg: CheckerConfig, job: dict, target: targets.Target,
        out: Outcome) -> None:
    """Uma comparação. Preenche `out`; exceção = erro do hub (status `error`)."""
    out.versions = applied_versions(hub, job["target_database_id"])
    out.log.append(f"banco {job['client']}/{job['environment']} ({target.database} em {target.host}:{target.port}); "
                   f"esperado: v0 de {job['client']} + versões {out.versions or 'nenhuma'}")
    src = choose_baseline(rcfg, hub, job["client"])
    if not has_v0(src):
        out.skipped = True
        out.reasons.append(f"o escopo {job['client']} não tem v0 registrada: sem ela não há esperado para comparar. "
                           "Registre a v0 em Gestão → Escopos.")
        out.log.append(out.reasons[-1])
        return
    expected_db = expected_template(hub, provider, rcfg, job["target_database_id"], job["client"], out.versions, src)
    expected = schema.snapshot(host=rcfg.check_host, port=rcfg.check_port, user=rcfg.check_user,
                               password=rcfg.check_password, database=expected_db, comments=True, raw=True)
    photo = strip_event_triggers(schema.snapshot(host=target.host, port=target.port, user=target.user,
                                                 password=target.password, database=target.database,
                                                 comments=True, raw=True, exclude_schemas=IGNORE_SCHEMAS))
    items = drift.compare(photo, expected, ignore=IGNORE)
    out.items = [_item(it) for it in items]
    if not items:
        out.color = "ok"
        out.log.append("sem drift: o schema do banco é o esperado")
        return
    s = drift.script(items)
    out.script_sql = s.sql
    out.log.append(f"{len(items)} diferença(s)")
    if s.unsupported:
        out.reasons.append(f"sem SQL de volta para: {', '.join(s.unsupported)}")

    fix = f"drift_fix_{job['id']}_{uuid.uuid4().hex[:6]}"
    with rcfg.admin_conn() as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(fix)))
    try:
        ok, err = _psql(rcfg, fix, photo)
        if not ok:
            raise RuntimeError(f"a foto do banco não restaurou na cópia: {err[-2000:]}")
        ok, err = _psql(rcfg, fix, s.sql) if s.sql else (True, "")
        if not ok:
            out.reasons.append(f"o SQL de volta falhou na cópia: {err[-1000:]}")
        else:
            diffs = schema_catalog.compare(_catalog(rcfg, expected_db), _catalog(rcfg, fix))
            if diffs:
                out.reasons.append("a cópia não ficou igual ao esperado: "
                                   + "; ".join(map(str, diffs[:MAX_DIFFS]))
                                   + (f" (+{len(diffs) - MAX_DIFFS})" if len(diffs) > MAX_DIFFS else ""))
            else:
                out.log.append("volta testada na cópia: o schema ficou igual ao esperado")
    finally:
        with rcfg.admin_conn() as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(fix)))
    out.reasons += data_loss(items, target) + data_blockers(items, target)
    out.color = "red" if out.reasons else "yellow"
