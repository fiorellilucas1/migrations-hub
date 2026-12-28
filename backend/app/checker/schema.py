"""Foto do schema (pg_dump --schema-only) normalizada, para comparar antes e depois."""
from __future__ import annotations

import difflib
import os
import re
import subprocess

# Linhas que mudam a cada dump, ou que vêm das tabelas de controle do Liquibase.
_VOLATILE = re.compile(r"^(\\restrict|\\unrestrict|-- Dumped (from|by)|SET |SELECT pg_catalog\.set_config)")
_ATTVER = re.compile(r",?\s*pg_attver=\d+")  # opção de coluna do PG 16 do pgdg, muda por banco


def snapshot(*, host: str, port: int, user: str, password: str, database: str, timeout: int = 120,
             comments: bool = False, raw: bool = False, exclude_schemas: tuple[str, ...] = ()) -> str:
    """`pg_dump --schema-only` do banco. `comments`: com os COMMENT ON (o drift compara); `raw`: sem normalizar (o
    drift normaliza do jeito dele, sem mexer no corpo das funções); `exclude_schemas`: schemas fora do dump."""
    args = ["pg_dump", "--schema-only", "--no-owner", "--no-privileges", *([] if comments else ["--no-comments"]),
            "--exclude-table=public.databasechangelog", "--exclude-table=public.databasechangeloglock",
            *(f"--exclude-schema={x}" for x in exclude_schemas),
            "-h", host, "-p", str(port), "-U", user, "-d", database]
    r = subprocess.run(args, env={**os.environ, "PGPASSWORD": password}, capture_output=True, text=True,
                       timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"pg_dump falhou: {r.stderr.strip()}")
    return r.stdout if raw else normalize(r.stdout)


_EMPTY_OPTIONS = re.compile(r"SET \(\s*\);$")


_DOLLAR = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")


def normalize(dump: str, keep_bodies: bool = False) -> str:
    """Tira do dump o que muda a cada execução. `keep_bodies`: o que está dentro de um corpo entre `$$` (função,
    procedure, DO) fica como está, com os espaços no fim da linha e as linhas em branco (o drift compara o corpo)."""
    out = []
    tag: str | None = None        # dentro de um corpo entre $tag$
    for line in dump.splitlines():
        inside = tag is not None
        if keep_bodies:
            for m in _DOLLAR.finditer(line):
                if tag is None:
                    tag = m.group()
                elif m.group() == tag:
                    tag = None
        if inside or tag is not None:          # a linha começa ou termina dentro do corpo: fica como está
            out.append(line)
            continue
        if _VOLATILE.match(line):
            continue
        line = _ATTVER.sub("", line)
        line = line.replace("WITH ()", "")
        if _EMPTY_OPTIONS.search(line):  # ALTER COLUMN ... SET (pg_attver=N) sem mais nada
            continue
        if line.strip() == "" and out and out[-1] == "":
            continue
        out.append(line.rstrip())
    return "\n".join(out).strip() + "\n"


def diff(before: str, after: str, max_lines: int = 400) -> str:
    lines = list(difflib.unified_diff(before.splitlines(), after.splitlines(), "antes", "depois", lineterm="", n=2))
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} linhas a mais)"]
    return "\n".join(lines)


def canonical(snapshot_text: str) -> str:
    """Forma para comparar dois schemas: ignora a ordem das colunas dentro de cada CREATE TABLE.

    Um rollback de DROP COLUMN recria a coluna no fim da tabela; a ordem física muda, mas o schema
    é equivalente. Para o diff mostrado ao DBA, use o texto normalizado mesmo.
    """
    out, block = [], None
    for line in snapshot_text.splitlines():
        if block is None:
            out.append(line)
            if line.startswith("CREATE TABLE ") and line.rstrip().endswith("("):
                block = []
        elif line.startswith(")"):
            out.extend(sorted(c.rstrip(",") for c in block))
            out.append(line)
            block = None
        else:
            block.append(line)
    return "\n".join(out)


_OBJECT = re.compile(r"^[+-]\s*(?:CREATE|ALTER)\s+(?:UNIQUE\s+)?(?:TABLE|INDEX|VIEW|MATERIALIZED VIEW|SEQUENCE|FUNCTION|TYPE)"
                     r"\s+(?:ONLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?([\w.\"]+)", re.I)


def diff_summary(text: str, max_objects: int = 5) -> str:
    """Uma linha para o detalhe do passo e o motivo da reprovação: quantas linhas mudaram e em quais objetos.
    O diff completo vai para o log do check."""
    changed = [x for x in text.splitlines() if x[:1] in "+-" and not x.startswith(("+++", "---"))]
    objects: list[str] = []
    for line in changed:
        m = _OBJECT.match(line)
        if m and m.group(1) not in objects:
            objects.append(m.group(1))
    where = ""
    if objects:
        more = f" e mais {len(objects) - max_objects}" if len(objects) > max_objects else ""
        where = f", em {', '.join(objects[:max_objects])}{more}"
    return (f"o rollback não voltou o schema ao estado anterior ({len(changed)} linha(s) diferentes{where}). "
            "O diff completo está no log do checker, na seção desfazer (diff).")
