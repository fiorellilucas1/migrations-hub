"""Regras de lint próprias, aplicadas ao SQL que o Liquibase vai executar (saída do update-sql).

Nível `error` reprova o check; `warning` só aparece para o DBA. O Squawk entra depois.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

ERROR, WARNING = "error", "warning"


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


_TABLE = r'([\w."]+)'
CREATE_TABLE = re.compile(rf"^CREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?{_TABLE}", re.I)
ALTER_TABLE = re.compile(rf"^ALTER\s+TABLE\s+(?:ONLY\s+)?(?:IF\s+EXISTS\s+)?{_TABLE}", re.I)
ADD_COLUMN = re.compile(r"\bADD\s+(?:COLUMN\s+)?(?!CONSTRAINT\b)(?!FOREIGN\b)(?!PRIMARY\b)(?!UNIQUE\b)(?!CHECK\b)", re.I)
NOT_NULL = re.compile(r"\bNOT\s+NULL\b", re.I)
DEFAULT = re.compile(r"\bDEFAULT\b", re.I)
IRREVERSIBLE = re.compile(r"^(DROP\s+TABLE|DROP\s+SCHEMA|TRUNCATE)\b|\bDROP\s+COLUMN\b", re.I)
CREATE_INDEX = re.compile(rf"^CREATE\s+(?:UNIQUE\s+)?INDEX\s+(CONCURRENTLY\s+)?.*?\bON\s+(?:ONLY\s+)?{_TABLE}", re.I)
ALTER_TYPE = re.compile(r"\bALTER\s+(?:COLUMN\s+)?[\w\"]+\s+(?:SET\s+DATA\s+)?TYPE\b", re.I)
ADD_FK = re.compile(r"\bFOREIGN\s+KEY\b", re.I)
NOT_VALID = re.compile(r"\bNOT\s+VALID\b", re.I)


def lint(sql: str) -> list[Finding]:
    findings: list[Finding] = []
    statements = [_norm(s) for s in split_statements(sql)]
    created = {m.group(1).lower() for s in statements if (m := CREATE_TABLE.match(s))}

    for s in statements:
        short = s if len(s) <= 300 else s[:297] + "..."
        alter = ALTER_TABLE.match(s)
        table = alter.group(1).lower() if alter else None

        if alter and table not in created and ADD_COLUMN.search(s) and NOT_NULL.search(s) and not DEFAULT.search(s):
            findings.append(Finding("not_null_without_default", ERROR,
                                    f"ADD COLUMN NOT NULL sem DEFAULT em {table}: falha se a tabela tiver linhas", short))
        if IRREVERSIBLE.search(s):
            findings.append(Finding("irreversible", WARNING,
                                    "Operação irreversível: o rollback recria a estrutura, mas não os dados", short))
        idx = CREATE_INDEX.match(s)
        if idx and not idx.group(1) and idx.group(2).lower() not in created:
            findings.append(Finding("index_without_concurrently", WARNING,
                                    f"CREATE INDEX sem CONCURRENTLY em {idx.group(2)}: bloqueia escrita durante a criação",
                                    short))
        if alter and ALTER_TYPE.search(s):
            findings.append(Finding("alter_column_type", WARNING,
                                    f"ALTER COLUMN TYPE em {table}: pode reescrever a tabela com lock", short))
        if alter and table not in created and ADD_FK.search(s) and not NOT_VALID.search(s):
            findings.append(Finding("foreign_key_without_not_valid", WARNING,
                                    f"FOREIGN KEY sem NOT VALID em {table}: valida todas as linhas com lock", short))
    return findings
