"""Lint do SQL que o Liquibase vai executar (saída do update-sql): o Squawk, a regra `irreversible` e as da casa.

Nível `error` reprova o check; `warning` só aparece para o DBA. O nível de cada regra vem da configuração
(app/lint_rules.py, Gestão → Linter).

- Squawk (binário na imagem do checker): roda com `--assume-in-transaction`, porque o Liquibase aplica cada
  changeset numa transação; assim ele entende a tabela criada na mesma migration. Sem a flag quando o SQL tem
  `CONCURRENTLY`, que o hub roda fora de transação. As regras desligadas nem rodam.
- `irreversible` (própria): é ela que liga a confirmação na aprovação (`acknowledge_irreversible`).
- As regras da casa (house.py): nomes, trechos obrigatórios e trechos proibidos.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass

from ..lint_rules import ERROR, IRREVERSIBLE as IRREVERSIBLE_RULE, OFF, SQUAWK_RULES, WARNING, LintConfig
from . import house
from .house import HouseRulesError

FACTORY = LintConfig()

SQUAWK_BIN = "squawk"
SQUAWK_TIMEOUT = 30


class SquawkError(Exception):
    """O Squawk não rodou ou devolveu algo inesperado. É problema do hub, não da migration."""


@dataclass(frozen=True)
class Finding:
    rule: str
    level: str
    message: str
    statement: str

    def to_dict(self) -> dict:
        return asdict(self)


def split_statements(sql: str) -> list[str]:
    """Divide em comandos por `;`, respeitando aspas simples, aspas duplas, `$$`/`$tag$` e comentários `--`."""
    out, buf, i, n = [], [], 0, len(sql)
    quote: str | None = None
    while i < n:
        c = sql[i]
        if quote:
            if sql.startswith(quote, i):
                buf.append(quote); i += len(quote); quote = None
                continue
            buf.append(c); i += 1
            continue
        if c in ("'", '"'):
            quote = c; buf.append(c); i += 1
            continue
        if c == "$":
            m = re.match(r"\$[A-Za-z_]*\$", sql[i:])
            if m:
                quote = m.group(0); buf.append(quote); i += len(quote)
                continue
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j == -1 else j + 1
            buf.append("\n")
            continue
        if c == ";":
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []; i += 1
            continue
        buf.append(c); i += 1
    stmt = "".join(buf).strip()
    if stmt:
        out.append(stmt)
    return out


def _norm(stmt: str) -> str:
    return " ".join(stmt.split())


def _short(stmt: str) -> str:
    s = _norm(stmt)
    return s if len(s) <= 300 else s[:297] + "..."


IRREVERSIBLE = re.compile(r"^(DROP\s+TABLE|DROP\s+SCHEMA|TRUNCATE)\b|\bDROP\s+COLUMN\b", re.I)
CONCURRENTLY = re.compile(r"\bCONCURRENTLY\b", re.I)


def _own_rules(sql: str, config: LintConfig = FACTORY) -> list[Finding]:
    return [Finding(IRREVERSIBLE_RULE, config.level(IRREVERSIBLE_RULE),
                    "Operação irreversível: o rollback recria a estrutura, mas não os dados",
                    _short(s))
            for s in split_statements(sql) if IRREVERSIBLE.search(_norm(s))]


def _statement_around(sql: str, line: int, column: int) -> str:
    """O comando que contém a posição (linha e coluna a partir de 0) que o Squawk apontou."""
    lines = sql.split("\n")
    offset = sum(len(x) + 1 for x in lines[:line]) + column
    start = sql.rfind(";", 0, offset) + 1
    end = sql.find(";", offset)
    text = sql[start:] if end == -1 else sql[start:end]
    text = "\n".join(x for x in text.split("\n") if not x.strip().startswith("--"))
    return _short(text)


def squawk_command(sql: str, pg_version: str | None = None, config: LintConfig = FACTORY) -> list[str]:
    off = [k for k in SQUAWK_RULES if config.level(k) == OFF]
    on = [k for k in SQUAWK_RULES if config.level(k) != OFF]   # as opcionais do Squawk só rodam com --include
    cmd = [SQUAWK_BIN, "--reporter", "json"]
    if off:
        cmd.append(f"--exclude={','.join(off)}")
    if on:
        cmd.append(f"--include={','.join(on)}")
    if not CONCURRENTLY.search(sql):
        cmd.append("--assume-in-transaction")
    if pg_version:
        cmd.append(f"--pg-version={pg_version}")
    return cmd


def squawk(sql: str, pg_version: str | None = None, config: LintConfig = FACTORY) -> list[Finding]:
    if shutil.which(SQUAWK_BIN) is None:
        raise SquawkError("squawk não está instalado na imagem do checker")
    cmd = squawk_command(sql, pg_version, config)
    try:
        # cwd "/": o Squawk procura um .squawk.toml subindo a partir da pasta atual; aqui não deve achar nenhum.
        r = subprocess.run(cmd, input=sql, capture_output=True, text=True, timeout=SQUAWK_TIMEOUT, cwd="/")
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SquawkError(f"squawk não rodou: {e}") from e
    try:
        items = json.loads(r.stdout or "[]")
    except json.JSONDecodeError as e:
        raise SquawkError(f"squawk (exit {r.returncode}) não devolveu JSON: {(r.stderr or r.stdout).strip()[:500]}") from e
    if r.returncode not in (0, 1) or not isinstance(items, list):
        raise SquawkError(f"squawk saiu com {r.returncode}: {r.stderr.strip()[:500]}")
    out = []
    for v in items:
        rule = v["rule_name"]
        message = v["message"] + (f". {v['help']}" if v.get("help") else "")
        out.append(Finding(rule, config.level(rule), message,
                           _statement_around(sql, v.get("line", 0), v.get("column", 0))))
    return out


def _without_title(sql: str) -> str:
    """Sem o título da requisição, que o Liquibase escreve como comentário na primeira linha do changeset: ele contaria
    como o "comentário no topo" da primeira function."""
    first, _, rest = sql.lstrip().partition("\n")
    return rest if first.startswith("-- ") else sql


def lint(sql: str, pg_version: str | None = None, config: LintConfig = FACTORY) -> list[Finding]:
    """Todos os achados. Levanta SquawkError ou HouseRulesError se uma das partes não rodar."""
    return (squawk(sql, pg_version, config) + _own_rules(sql, config)
            + [Finding(**f) for f in house.run(_without_title(sql), config.house)])
