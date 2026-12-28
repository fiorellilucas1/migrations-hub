"""Padrões do time na hora de pedir: as regras da casa ligadas, conferidas no que a pessoa está escrevendo.

É a prévia do que o check vai dizer (o motor é o mesmo, app/checker/house.py), sem o Squawk, que só roda no check. No
modo guiado ainda não existe SQL: a conferência é pelo que cada operação cria (nomes, colunas, tipos, chave primária).
Regra que lê o texto do comando fica para o check (`later`).
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from . import lint_rules
from .checker import house

NAMED = {"create_index": "index", "add_foreign_key": "foreign_key", "add_unique": "unique",
         "add_primary_key": "primary_key"}


def operation_objects(op: dict[str, Any]) -> list[dict[str, Any]]:
    """Os objetos que a operação guiada cria ou renomeia. A PK do create_table sai como `made_pk`: conta para "precisa
    ter chave primária", mas o nome dela (`<tabela>_pkey`) é o Liquibase que dá, não a pessoa."""
    kind = op["type"]
    table = str(op.get("table") or "").split(".")[-1]

    def obj(target: str, name: str | None, of: str | None = None, **more: Any) -> list[dict[str, Any]]:
        name = (name or "").strip()
        return [{"target": target, "name": name, "table": of, "created": False, **more}] if name else []

    def column(c: dict[str, Any]) -> list[dict[str, Any]]:
        return obj("column", c["name"], table, created=True, type=house.norm_type(c["data_type"] or "") or None)

    if kind == "create_table":
        pk = obj("made_pk", f"{table}_pkey", table) if any(c.get("primary_key") for c in op["columns"]) else []
        return obj("table", table, created=True) + [o for c in op["columns"] for o in column(c)] + pk
    if kind == "add_column":
        return column(op["column"])
    if kind in NAMED:
        return obj(NAMED[kind], op["name"], table)
    if kind == "rename_table":
        return obj("table", op["new_name"])
    if kind == "rename_column":
        return obj("column", op["new_name"], table)
    if kind == "create_sequence":
        return obj("sequence", op["sequence"].split(".")[-1])
    if kind == "rename_sequence":
        return obj("sequence", op["new_name"])
    return []


def _shown(rule: dict[str, Any], guided: bool) -> dict[str, Any]:
    """A regra como a tela de requisição usa. A de formato vai como `name`, com a expressão: é dela que sai o nome
    sugerido no guiado. `hint`: o que fazer, em português. `later`: só dá para conferir no check."""
    out = {k: rule[k] for k in ("key", "name", "target", "kind", "pattern", "message", "level")}
    out |= {"hint": None, "checked": 0, "later": guided and house.needs_sql(rule)}
    if rule["kind"] == "format":
        out |= {"kind": "name", "pattern": house.format_pattern(rule["target"], rule["params"]),
                "hint": house.format_hint(rule["target"], rule["params"]).capitalize()}
    return out


def review(conn: Connection, *, sql: str | None = None, operations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """As regras ligadas, quantos objetos cada uma conferiu e o que acusou. `error`: uma regra não rodou."""
    rules = lint_rules.load(conn).house
    out: dict[str, Any] = {"rules": [_shown(r, operations is not None) for r in rules], "findings": [], "error": None}
    try:
        if operations is not None:
            result = house.inspect(rules, objects=[operation_objects(o) for o in operations])
        else:
            result = house.inspect(rules, sql=sql or "")
    except house.HouseRulesError as e:
        return {**out, "error": str(e)}
    for r in out["rules"]:
        r["checked"] = result["checked"].get(r["key"], 0)
    return {**out, "findings": result["findings"]}
