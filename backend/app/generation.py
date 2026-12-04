"""Geração do arquivo de changelog do Liquibase a partir de uma requisição.

Função pura: não acessa banco, Git nem HTTP. O mesmo resultado sai sempre da mesma requisição (e dos mesmos
`facts`), por isso o hub não guarda o arquivo gerado; o worker chama `generate` de novo na hora do commit.

`facts` é o estado das colunas que algumas operações do modo guiado precisam (lido de `scope_schema` e guardado
na requisição): {"schema.tabela.coluna": {"default": str | None, "nullable": bool}}.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

import yaml

IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
DATA_TYPE = re.compile(r"^[a-z][a-z0-9_ ]*(\(\d+(,\s*\d+)?\))?(\[\])?$")
# Escopo = `<nome>` ou `<nome>:<ambiente>`. `whitelabel` é um cliente (tem bancos próprios) e o escopo de todos ao
# mesmo tempo: `whitelabel` vale para todos os bancos, `whitelabel:dev` para todos os de dev; `flamengo` para os
# bancos do flamengo em todos os ambientes, `flamengo:dev` só para aquele banco.
ENVIRONMENTS = ("dev", "stg", "prod")
SCOPE = re.compile(r"^(?P<client>[a-z0-9_-]+)(?::(?P<env>dev|stg|prod))?$")
DB_SCOPE = re.compile(r"^(?P<client>[a-z0-9_-]+):(?P<env>dev|stg|prod)$")   # o de um banco (cliente:ambiente)
SHARED = "whitelabel"
# Linhas que o Liquibase interpreta como diretiva dentro de SQL formatado.
LIQUIBASE_DIRECTIVE = re.compile(r"^\s*--\s*(liquibase|changeset|rollback|comment|precondition)", re.I | re.M)

CONCURRENTLY = re.compile(r"\bconcurrently\b", re.I)
# Bloco entre $$ ou $tag$ (corpo de função, procedure, DO): tem ";" dentro, então o SQL não pode ser cortado em ";".
DOLLAR_QUOTE = re.compile(r"\$[A-Za-z_]*\$")


class _Dumper(yaml.SafeDumper):
    """YAML com texto de várias linhas em bloco (|), para o SQL do modo SQL ficar legível no arquivo."""


def _str_presenter(dumper: yaml.SafeDumper, value: str):
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str_presenter)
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
    """`flamengo:dev` -> `flamengo-dev`; `whitelabel` -> `whitelabel` (label do Liquibase e pasta do arquivo)."""
    return scope.replace(":", "-")


def scope_parts(scope: str) -> tuple[str, str | None]:
    """(cliente, ambiente) do escopo; ambiente None quando vale para todos."""
    m = SCOPE.match(scope)
    if not m:
        raise ValueError(f"escopo inválido: {scope}")
    return m.group("client"), m.group("env")


def is_shared(scope: str) -> bool:
    """O escopo vale para mais de um banco: `whitelabel`, `whitelabel:<ambiente>` ou `<cliente>` sem ambiente."""
    client, env = scope_parts(scope)
    return client == SHARED or env is None


def covers(scope: str, client: str, environment: str) -> bool:
    """O escopo vale para o banco (cliente, ambiente)?"""
    c, e = scope_parts(scope)
    return (c == SHARED or c == client) and (e is None or e == environment)


def scopes_of(client: str, environment: str) -> list[str]:
    """Os escopos que valem para o banco: o dele, o do cliente, o whitelabel do ambiente e o whitelabel."""
    out = [f"{client}:{environment}", client, f"{SHARED}:{environment}", SHARED]
    return list(dict.fromkeys(out))


# SQL: o escopo `col` vale para o banco (client, environment).
SCOPE_COVERS_SQL = "{col} IN ('whitelabel', 'whitelabel:' || {env}, {client}, {client} || ':' || {env})"


def target_scope(client: str, environment: str) -> str:
    """O escopo de um banco de destino (o da v0 e o dos checks)."""
    return f"{client}:{environment}"


def state_key(client: str, environment: str) -> str:
    """A chave do schema de um banco em `scope_schema`. A do banco do whitelabel não pode ser `whitelabel:<amb>`,
    que é o comum a todos os bancos do ambiente: fica `whitelabel@<amb>` (só o runner usa)."""
    return f"{SHARED}@{environment}" if client == SHARED else f"{client}:{environment}"


def target_labels(client: str, environment: str) -> str:
    """Filtro de label do Liquibase de um banco: os escopos que valem para ele."""
    return " or ".join(scope_label(s) for s in scopes_of(client, environment))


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


def _ident(value: Any, what: str, where: str, errors: list[str]) -> str:
    """Nome simples (coluna, índice, restrição, novo nome): minúsculas, até 63 caracteres."""
    if not isinstance(value, str) or not IDENT.match(value):
        errors.append(f"{where}: {what} '{value}' inválido; use letras minúsculas, números e _")
        return ""
    return value


def _columns(values: Any, what: str, where: str, errors: list[str]) -> list[str]:
    cols = [_ident(c, what, where, errors) for c in (values or [])]
    if not cols:
        errors.append(f"{where}: informe ao menos uma coluna em {what}")
    for dup in sorted({c for c in cols if c and cols.count(c) > 1}):
        errors.append(f"{where}: coluna '{dup}' repetida em {what}")
    return cols


def _default(value: Any, where: str, errors: list[str]) -> str:
    default = (value or "").strip() if isinstance(value, str) else ""
    if not (DEFAULT_LITERAL.match(default) or default.lower() in DEFAULT_FUNCTIONS):
        errors.append(f"{where}: default '{value}' não aceito; use número, texto entre aspas simples, true, false, "
                      f"null ou uma de: {', '.join(sorted(DEFAULT_FUNCTIONS))}")
    return default


# Operações cujo rollback depende do estado anterior da coluna. add_primary_key: o Postgres torna as colunas da
# PK NOT NULL sozinho, e o rollback automático (DROP CONSTRAINT) não volta a nulabilidade.
FACT_OPS = {"set_default", "set_not_null", "drop_not_null", "add_primary_key"}
FACTS_MISSING = ("estado do schema do escopo ainda não foi lido pelo runner (precisa dele para {ops}); "
                 "tente de novo em instantes")


def fact_keys(operations: list[dict[str, Any]]) -> list[str]:
    """As colunas (schema.tabela.coluna) que a geração precisa conhecer."""
    keys = set()
    for op in operations:
        if op.get("type") == "add_primary_key":
            cols = op.get("columns") if isinstance(op.get("columns"), list) else []
            keys |= {f"{op.get('table', '')}.{str(c).strip()}" for c in cols if str(c).strip()}
        elif op.get("type") in FACT_OPS:
            keys.add(f"{op.get('table', '')}.{op.get('column', '')}")
    return sorted(keys)


def _check_fact(op: dict[str, Any], fact: dict[str, Any] | None, where: str, errors: list[str]) -> None:
    """set_not_null / drop_not_null sobre coluna que já está no estado pedido: o rollback desfaria o que a
    migration não fez. Coluna fora dos fatos (criada na própria requisição ou inexistente): sem checagem."""
    if fact is None:
        return
    col = f"{op.get('table')}.{op.get('column')}"
    if op["type"] == "set_not_null" and fact["nullable"] is False:
        errors.append(f"{where}: a coluna {col} já é NOT NULL")
    if op["type"] == "drop_not_null" and fact["nullable"] is True:
        errors.append(f"{where}: a coluna {col} já aceita nulo")


def _inverse(change: dict[str, Any], previous_default: str | None) -> dict[str, Any]:
    """O change que desfaz `change` (para um bloco rollback explícito). Mesmo resultado do automático do
    Liquibase, menos no addDefaultValue, que volta ao default anterior quando havia um."""
    kind, c = next(iter(change.items()))
    tbl = {"schemaName": c.get("schemaName"), "tableName": c.get("tableName")}
    if kind == "createTable":
        return {"dropTable": tbl}
    if kind == "addColumn":
        return {"dropColumn": {**tbl, "columnName": c["columns"][0]["column"]["name"]}}
    if kind == "createIndex":
        return {"dropIndex": {**tbl, "indexName": c["indexName"]}}
    if kind == "addForeignKeyConstraint":
        return {"dropForeignKeyConstraint": {"baseTableSchemaName": c["baseTableSchemaName"],
                                             "baseTableName": c["baseTableName"],
                                             "constraintName": c["constraintName"]}}
    if kind == "addUniqueConstraint":
        return {"dropUniqueConstraint": {**tbl, "constraintName": c["constraintName"]}}
    if kind == "addPrimaryKey":
        return {"dropPrimaryKey": {**tbl, "constraintName": c["constraintName"]}}
    if kind == "addNotNullConstraint":
        return {"dropNotNullConstraint": {**tbl, "columnName": c["columnName"]}}
    if kind == "dropNotNullConstraint":
        return {"addNotNullConstraint": {**tbl, "columnName": c["columnName"]}}
    if kind == "addDefaultValue":
        if previous_default is not None:
            return {"addDefaultValue": {**tbl, "columnName": c["columnName"],
                                        "defaultValueComputed": previous_default}}
        return {"dropDefaultValue": {**tbl, "columnName": c["columnName"]}}
    if kind == "renameColumn":
        return {"renameColumn": {**tbl, "oldColumnName": c["newColumnName"], "newColumnName": c["oldColumnName"]}}
    if kind == "renameTable":
        return {"renameTable": {"schemaName": c["schemaName"], "oldTableName": c["newTableName"],
                                "newTableName": c["oldTableName"]}}
    if kind == "createSequence":
        return {"dropSequence": {"schemaName": c["schemaName"], "sequenceName": c["sequenceName"]}}
    if kind == "renameSequence":
        return {"renameSequence": {"schemaName": c["schemaName"], "oldSequenceName": c["newSequenceName"],
                                   "newSequenceName": c["oldSequenceName"]}}
    raise ValueError(f"sem inverso para {kind}")


def _other_change(op: dict[str, Any], schema_name: str, table_name: str, where: str,
                  errors: list[str]) -> dict[str, Any] | None:
    """As operações além de create_table e add_column."""
    t = op.get("type")
    tbl = {"schemaName": schema_name, "tableName": table_name}
    if t == "create_index":
        cols = _columns(op.get("columns"), "columns", where, errors)
        return {"createIndex": {**tbl, "indexName": _ident(op.get("name"), "nome do índice", where, errors),
                                "unique": bool(op.get("unique")),
                                "columns": [{"column": {"name": c}} for c in cols]}}
    if t == "add_foreign_key":
        cols = _columns(op.get("columns"), "columns", where, errors)
        ref = _table(op.get("references_table", ""), where, errors) or ("", "")
        ref_cols = _columns(op.get("references_columns"), "references_columns", where, errors)
        if cols and ref_cols and len(cols) != len(ref_cols):
            errors.append(f"{where}: columns e references_columns precisam ter a mesma quantidade")
        # validate: false gera NOT VALID: a FK não varre as linhas que já existem (sem lock longo).
        return {"addForeignKeyConstraint": {
            "baseTableSchemaName": schema_name, "baseTableName": table_name, "baseColumnNames": ", ".join(cols),
            "referencedTableSchemaName": ref[0], "referencedTableName": ref[1],
            "referencedColumnNames": ", ".join(ref_cols),
            "constraintName": _ident(op.get("name"), "nome da restrição", where, errors), "validate": False}}
    if t in ("add_unique", "add_primary_key"):
        cols = _columns(op.get("columns"), "columns", where, errors)
        kind = "addUniqueConstraint" if t == "add_unique" else "addPrimaryKey"
        return {kind: {**tbl, "columnNames": ", ".join(cols),
                       "constraintName": _ident(op.get("name"), "nome da restrição", where, errors)}}
    if t in ("set_not_null", "drop_not_null"):
        kind = "addNotNullConstraint" if t == "set_not_null" else "dropNotNullConstraint"
        return {kind: {**tbl, "columnName": _ident(op.get("column"), "coluna", where, errors)}}
    if t == "set_default":
        return {"addDefaultValue": {**tbl, "columnName": _ident(op.get("column"), "coluna", where, errors),
                                    "defaultValueComputed": _default(op.get("default"), where, errors)}}
    if t == "rename_column":
        return {"renameColumn": {**tbl, "oldColumnName": _ident(op.get("column"), "coluna", where, errors),
                                 "newColumnName": _ident(op.get("new_name"), "novo nome", where, errors)}}
    if t == "rename_table":
        return {"renameTable": {"schemaName": schema_name, "oldTableName": table_name,
                                "newTableName": _ident(op.get("new_name"), "novo nome", where, errors)}}
    return None


def _sequence_change(op: dict[str, Any], where: str, errors: list[str]) -> dict[str, Any]:
    parts = (op.get("sequence") or "").split(".")
    if len(parts) != 2 or not all(IDENT.match(p) for p in parts):
        errors.append(f"{where}: sequência '{op.get('sequence', '')}' inválida; use schema.sequencia em minúsculas")
        parts = ["", ""]
    if op.get("type") == "rename_sequence":
        return {"renameSequence": {"schemaName": parts[0], "oldSequenceName": parts[1],
                                   "newSequenceName": _ident(op.get("new_name"), "novo nome", where, errors)}}
    change: dict[str, Any] = {"schemaName": parts[0], "sequenceName": parts[1]}
    for key, attr in (("start", "startValue"), ("increment", "incrementBy")):
        value = op.get(key)
        if value is not None:
            if not isinstance(value, int) or isinstance(value, bool) or (key == "increment" and value == 0):
                errors.append(f"{where}: {key} precisa ser um número inteiro" + (" diferente de 0" if key == "increment" else ""))
            change[attr] = value
    return {"createSequence": change}


SEQUENCE_OPS = {"create_sequence", "rename_sequence"}


def _guided_changes(operations: list[dict[str, Any]], facts: dict[str, Any] | None,
                    errors: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """Os changes e, quando alguma operação precisa, o rollback explícito (inverso de todos, na ordem reversa).
    Sem necessidade, o rollback é None e vale o automático do Liquibase."""
    changes: list[dict[str, Any]] = []
    previous: list[str | None] = []  # default anterior de cada change (só addDefaultValue usa)
    implied: list[list[str]] = []    # colunas que a PK tornou NOT NULL (só addPrimaryKey usa)
    # Nulabilidade de cada coluna ("schema.tabela.coluna") no ponto atual da requisição: começa nos fatos e
    # segue as operações. Coluna desconhecida (fora dos fatos e não criada aqui) fica de fora.
    nullable: dict[str, bool] = {k: v["nullable"] for k, v in (facts or {}).items() if "nullable" in v}
    seen_columns: set[tuple[str, str]] = set()
    needed = [op["type"] for op in operations if op.get("type") in FACT_OPS]
    if needed and facts is None:
        errors.append(FACTS_MISSING.format(ops=", ".join(sorted(set(needed)))))
        facts = {}
    facts = facts or {}
    explicit = False
    for i, op in enumerate(operations, start=1):
        where = f"operação {i} ({op.get('type')})"
        fact = None
        if op.get("type") in FACT_OPS:
            fact = facts.get(f"{op.get('table', '')}.{op.get('column', '')}")
            _check_fact(op, fact, where, errors)
        prev = fact["default"] if fact and op.get("type") == "set_default" else None
        if prev is not None:
            explicit = True
        made_not_null: list[str] = []
        t, tbl_name = op.get("type"), op.get("table", "")
        if t == "add_primary_key" and isinstance(op.get("columns"), list):
            cols = [str(c).strip() for c in op["columns"] if str(c).strip()]
            made_not_null = [c for c in cols if nullable.get(f"{tbl_name}.{c}") is True]
            if made_not_null:
                explicit = True
            for c in cols:
                nullable[f"{tbl_name}.{c}"] = False
        elif t in ("set_not_null", "drop_not_null"):
            nullable[f"{tbl_name}.{op.get('column', '')}"] = t == "drop_not_null"
        elif t == "add_column":
            col = op.get("column") or {}
            nullable[f"{tbl_name}.{col.get('name', '')}"] = bool(col.get("nullable", True))
        elif t == "create_table":
            for c in op.get("columns") or []:
                nullable[f"{tbl_name}.{c.get('name', '')}"] = bool(c.get("nullable", True)) and not c.get("primary_key")
        before = len(changes)
        if op.get("type") in SEQUENCE_OPS:
            changes.append(_sequence_change(op, where, errors))
            previous.append(None)
            implied.append([])
            continue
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
            other = _other_change(op, schema_name, table_name, where, errors)
            if other is None:
                errors.append(f"{where}: operação não suportada no modo guiado; use o modo SQL")
            else:
                changes.append(other)
        previous.extend([prev] * (len(changes) - before))
        implied.extend([made_not_null] * (len(changes) - before))
    if not explicit or errors:
        return changes, None
    rollback: list[dict[str, Any]] = []
    for c, p, imp in reversed(list(zip(changes, previous, implied))):
        rollback.append(_inverse(c, p))
        if imp:  # depois do DROP CONSTRAINT, as colunas voltam a aceitar nulo, como antes da PK
            tbl = next(iter(c.values()))
            rollback.extend({"dropNotNullConstraint": {"schemaName": tbl["schemaName"], "tableName": tbl["tableName"],
                                                       "columnName": col}} for col in imp)
    return changes, rollback


def generate(*, request_id: int, title: str, mode: str, scope: str, input: dict[str, Any],
             author: str, facts: dict[str, Any] | None = None) -> GeneratedFile:
    """Gera o arquivo do changelog. Levanta GenerationError com todos os problemas encontrados."""
    errors: list[str] = []
    if not SCOPE.match(scope):
        errors.append(f"escopo '{scope}' inválido; use <cliente> ou <cliente>:<ambiente> (ex.: flamengo, flamengo:dev, "
                      "whitelabel, whitelabel:dev)")
    slug = slugify(title)
    label = scope_label(scope)
    changeset_id = f"r{request_id}-{slug}"
    header = f"Gerado pelo hub a partir da requisição {request_id}. Não editar à mão."

    if mode == "guided":
        changes, rollback = _guided_changes(input.get("operations") or [], facts, errors)
        if errors:
            raise GenerationError(errors)
        changeset = {
            "id": changeset_id,
            "author": author,
            "labels": label,
            "comment": _one_line(title),
            "changes": changes,
        }
        if rollback is not None:
            changeset["rollback"] = rollback
        doc = {"databaseChangeLog": [{"changeSet": changeset}]}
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
        # YAML com dois changes `sql`, e não o "SQL formatado" do Liquibase: nele, as linhas --rollback são sempre
        # cortadas em ";", e um rollback com função ($$ ... $$) quebra. No YAML, cada lado tem o próprio splitStatements.
        def sql_change(text: str) -> dict[str, Any]:
            change: dict[str, Any] = {"sql": text}
            if DOLLAR_QUOTE.search(text):
                change = {"splitStatements": False, "sql": text}
            return {"sql": change}

        changeset: dict[str, Any] = {"id": changeset_id, "author": author, "labels": label, "comment": _one_line(title)}
        # CREATE/DROP INDEX CONCURRENTLY não roda dentro de transação.
        if CONCURRENTLY.search(sql) or CONCURRENTLY.search(rollback):
            changeset["runInTransaction"] = False
        changeset["changes"] = [sql_change(sql)]
        changeset["rollback"] = [sql_change(rollback)]
        body = yaml.dump({"databaseChangeLog": [{"changeSet": changeset}]}, Dumper=_Dumper, sort_keys=False,
                         allow_unicode=True)
        return GeneratedFile(f"changelogs/{label}/r{request_id}_{slug}.yaml", f"# {header}\n{body}", changeset_id)

    raise GenerationError([f"modo '{mode}' inválido"])
