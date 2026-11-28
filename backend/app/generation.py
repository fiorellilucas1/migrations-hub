"""Geração do arquivo de changelog do Liquibase a partir de uma requisição.

Função pura: não acessa banco, Git nem HTTP. O mesmo resultado sai sempre da mesma requisição,
por isso o hub não guarda o arquivo gerado; o Backend 2 chama `generate` de novo na hora do commit.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import yaml

IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
DATA_TYPE = re.compile(r"^[a-z][a-z0-9_ ]*(\(\d+(,\s*\d+)?\))?(\[\])?$")
SCOPE = re.compile(r"^(core|client:[a-z0-9_-]+)$")
# Linhas que o Liquibase interpreta como diretiva dentro de SQL formatado.
LIQUIBASE_DIRECTIVE = re.compile(r"^\s*--\s*(liquibase|changeset|rollback|comment|precondition)", re.I | re.M)

CONCURRENTLY = re.compile(r"\bconcurrently\b", re.I)
# Default de coluna: só literal (número, texto entre aspas, true/false/null) ou uma função da lista.
# Qualquer outra coisa é recusada, porque o Liquibase põe o valor no SQL sem escapar.
DEFAULT_LITERAL = re.compile(r"^(-?\d+(\.\d+)?|'([^'\\]|'')*'|true|false|null)$", re.I)
DEFAULT_FUNCTIONS = {"now()", "current_date", "current_timestamp", "localtimestamp", "gen_random_uuid()"}

SLUG_MAX = 40


class GenerationError(Exception):
    """A requisição está bem formada, mas não dá para gerar a migration. `errors` lista todos os motivos."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class GeneratedFile:
    file_path: str
    content: str
    changeset_id: str


def _slug_base(title: str) -> str:
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")


def title_has_slug(title: str) -> bool:
    """O título precisa ter ao menos uma letra ou número, que é o que vira o slug do arquivo e da branch."""
    return bool(_slug_base(title))


def slugify(title: str) -> str:
    slug = _slug_base(title)
    if len(slug) > SLUG_MAX:
        slug = slug[:SLUG_MAX].rsplit("-", 1)[0] or slug[:SLUG_MAX]
    return slug or "migration"


def scope_label(scope: str) -> str:
    """`core` -> `core`; `client:clientea` -> `client-clientea` (label do Liquibase e pasta do arquivo)."""
    return scope.replace(":", "-")


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _table(name: str, where: str, errors: list[str]) -> tuple[str, str] | None:
    parts = name.split(".")
    if len(parts) != 2 or not all(IDENT.match(p) for p in parts):
        errors.append(f"{where}: tabela '{name}' inválida; use schema.tabela em minúsculas")
        return None
    return parts[0], parts[1]


def _column(col: dict[str, Any], where: str, allow_pk: bool, errors: list[str]) -> dict[str, Any]:
    name = col.get("name", "")
    data_type = col.get("data_type", "").strip().lower()
    if not IDENT.match(name):
        errors.append(f"{where}: nome de coluna '{name}' inválido")
    if not DATA_TYPE.match(data_type):
        errors.append(f"{where}: tipo '{col.get('data_type', '')}' inválido na coluna '{name}'")
    if col.get("primary_key") and not allow_pk:
        errors.append(f"{where}: primary_key só é aceito em create_table (coluna '{name}')")

    column: dict[str, Any] = {"name": name, "type": data_type}
    default = col.get("default")
    if default not in (None, ""):
        default = default.strip()
        if not (DEFAULT_LITERAL.match(default) or default.lower() in DEFAULT_FUNCTIONS):
            errors.append(f"{where}: default '{col['default']}' não aceito na coluna '{name}'; use número, "
                          f"texto entre aspas simples, true, false, null ou uma de: "
                          f"{', '.join(sorted(DEFAULT_FUNCTIONS))}")
        column["defaultValueComputed"] = default
    constraints: dict[str, Any] = {}
    if col.get("primary_key"):
        constraints["primaryKey"] = True
        constraints["nullable"] = False
    elif col.get("nullable", True) is False:
        constraints["nullable"] = False
    if constraints:
        column["constraints"] = constraints
    return {"column": column}


def _guided_changes(operations: list[dict[str, Any]], errors: list[str]) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    seen_columns: set[tuple[str, str]] = set()
    for i, op in enumerate(operations, start=1):
        where = f"operação {i} ({op.get('type')})"
        table = _table(op.get("table", ""), where, errors)
        schema_name, table_name = table if table else ("", "")

        if op.get("type") == "create_table":
            cols = op.get("columns") or []
            names = [c.get("name") for c in cols]
            for dup in sorted({n for n in names if names.count(n) > 1}):
                errors.append(f"{where}: coluna '{dup}' repetida")
            changes.append({"createTable": {
                "schemaName": schema_name,
                "tableName": table_name,
                "columns": [_column(c, where, True, errors) for c in cols],
            }})
        elif op.get("type") == "add_column":
            col = op.get("column") or {}
            key = (op.get("table", ""), col.get("name", ""))
            if key in seen_columns:
                errors.append(f"{where}: coluna '{key[1]}' adicionada mais de uma vez em {key[0]}")
            seen_columns.add(key)
            changes.append({"addColumn": {
                "schemaName": schema_name,
                "tableName": table_name,
                "columns": [_column(col, where, False, errors)],
            }})
        else:
            errors.append(f"{where}: operação não suportada no modo guiado; use o modo SQL")
    return changes


def generate(*, request_id: int, title: str, mode: str, scope: str, input: dict[str, Any],
             author: str) -> GeneratedFile:
    """Gera o arquivo do changelog. Levanta GenerationError com todos os problemas encontrados."""
    errors: list[str] = []
    if not SCOPE.match(scope):
        errors.append(f"escopo '{scope}' inválido; use core ou client:<nome>")
    slug = slugify(title)
    label = scope_label(scope)
    changeset_id = f"r{request_id}-{slug}"
    header = f"Gerado pelo hub a partir da requisição {request_id}. Não editar à mão."

    if mode == "guided":
        changes = _guided_changes(input.get("operations") or [], errors)
        if errors:
            raise GenerationError(errors)
        doc = {"databaseChangeLog": [{"changeSet": {
            "id": changeset_id,
            "author": author,
            "labels": label,
            "comment": _one_line(title),
            "changes": changes,
        }}]}
        body = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True)
        return GeneratedFile(f"changelogs/{label}/r{request_id}_{slug}.yaml", f"# {header}\n{body}", changeset_id)

    if mode == "sql":
        sql = (input.get("sql") or "").strip()
        rollback = (input.get("rollback_sql") or "").strip()
        if not sql:
            errors.append("sql vazio")
        if not rollback:
            errors.append("rollback_sql vazio; no modo SQL o desfazer é obrigatório")
        for field, text in (("sql", sql), ("rollback_sql", rollback)):
            if LIQUIBASE_DIRECTIVE.search(text):
                errors.append(f"{field} tem linha de diretiva do Liquibase (--changeset, --rollback...); remova")
        if errors:
            raise GenerationError(errors)
        split = " splitStatements:false" if "$$" in sql else ""
        # CREATE/DROP INDEX CONCURRENTLY não roda dentro de transação.
        if CONCURRENTLY.search(sql) or CONCURRENTLY.search(rollback):
            split += " runInTransaction:false"
        rollback_lines = "\n".join(f"--rollback {line}" for line in rollback.splitlines() if line.strip())
        content = (
            "--liquibase formatted sql\n\n"
            f"-- {header}\n"
            f"--changeset {author}:{changeset_id} labels:{label}{split}\n"
            f"--comment: {_one_line(title)}\n"
            f"{sql}\n"
            f"{rollback_lines}\n"
        )
        return GeneratedFile(f"changelogs/{label}/r{request_id}_{slug}.sql", content, changeset_id)

    raise GenerationError([f"modo '{mode}' inválido"])
