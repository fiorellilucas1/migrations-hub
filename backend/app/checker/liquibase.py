"""Chamada ao Liquibase (CLI instalado na imagem do checker) e leitura da saída do update-sql."""
from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    exit_code: int
    output: str
    seconds: float


class Liquibase:
    def __init__(self, *, host: str, port: int, user: str, password: str, timeout: int = 120,
                 binary: str = "liquibase", url_params: str = ""):
        self.host, self.port, self.user, self.password = host, port, user, password
        self.timeout, self.binary = timeout, binary
        self.url_params = url_params  # parâmetros da URL JDBC, sem o "?" (ex.: options=-c%20lock_timeout%3D10s)

    def run(self, database: str, changelog_dir: Path, changelog_file: str, command: list[str],
            label_filter: str | None = None) -> CommandResult:
        args = [self.binary, "--show-banner=false", f"--search-path={changelog_dir}",
                f"--changelog-file={changelog_file}",
                f"--url=jdbc:postgresql://{self.host}:{self.port}/{database}"
                + (f"?{self.url_params}" if self.url_params else ""), *command]
        if label_filter:
            args.append(f"--label-filter={label_filter}")
        env = {**os.environ, "LIQUIBASE_COMMAND_USERNAME": self.user,
               "LIQUIBASE_COMMAND_PASSWORD": self.password, "LIQUIBASE_ANALYTICS_ENABLED": "false"}
        start = time.monotonic()
        try:
            r = subprocess.run(args, env=env, capture_output=True, text=True, timeout=self.timeout)
            code, out = r.returncode, (r.stdout + r.stderr)
        except subprocess.TimeoutExpired as e:
            code, out = -1, f"{(e.stdout or '')}{(e.stderr or '')}\nTIMEOUT depois de {self.timeout}s"
        return CommandResult(code == 0, code, out.strip(), round(time.monotonic() - start, 2))


_CHANGESET_HEADER = re.compile(r"^-- Changeset (\S+)::(\S+)::(\S+)\s*$")
_HOUSEKEEPING = re.compile(r"^(INSERT INTO public\.databasechangelog|UPDATE public\.databasechangeloglock|"
                           r"-- Release Database Lock|-- Lock Database|-- \*{5,})", re.I)


def changeset_sql(update_sql_output: str, file_path: str, changeset_id: str) -> str:
    """Pega, na saída do update-sql, só o SQL do changeset pedido (sem as tabelas de controle do Liquibase)."""
    lines, capturing, out = update_sql_output.splitlines(), False, []
    for line in lines:
        m = _CHANGESET_HEADER.match(line)
        if m:
            capturing = m.group(1) == file_path and m.group(2) == changeset_id
            continue
        if capturing:
            if _HOUSEKEEPING.match(line):
                capturing = False
                continue
            out.append(line)
    return "\n".join(out).strip()


_ROLLBACK_HEADER = re.compile(r"^-- Rolling Back ChangeSet: (\S+)::(\S+)::(\S+)\s*$")
_ROLLBACK_END = re.compile(r"^(DELETE FROM public\.databasechangelog|-- Rolling Back ChangeSet:|-- Release Database Lock)", re.I)


def changeset_rollback_sql(rollback_sql_output: str, file_path: str, changeset_id: str) -> str:
    """Pega, na saída do rollback-count-sql, só o SQL que desfaz o changeset pedido."""
    out, capturing = [], False
    for line in rollback_sql_output.splitlines():
        m = _ROLLBACK_HEADER.match(line)
        if m:
            capturing = m.group(1) == file_path and m.group(2) == changeset_id
            continue
        if capturing:
            if _ROLLBACK_END.match(line):
                capturing = False
                continue
            out.append(line)
    return "\n".join(out).strip()
