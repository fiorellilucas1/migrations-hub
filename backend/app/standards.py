"""Padrões do time na hora de pedir: as regras da casa ligadas, conferidas no que a pessoa está escrevendo.

É a prévia do que o check vai dizer (o motor é o mesmo, app/runner/house.py), sem o Squawk, que só roda no check. No
modo guiado ainda não existe SQL: a conferência é pelos nomes que cada operação cria. Regra de trecho em tabela e em
qualquer comando (`require`, `forbid`) fica para o check.
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from . import lint_rules
from .runner import house

NAMED = {"create_index": "index", "add_foreign_key": "foreign_key", "add_unique": "unique",
         "add_primary_key": "primary_key"}


def operation_objects(op: dict[str, Any]) -> list[dict[str, Any]]:
    """Os objetos que a operação guiada cria ou renomeia. A PK do create_table fica de fora: quem dá o nome é o
    Liquibase (`<tabela>_pkey`), não a pessoa."""
    kind = op["type"]
    table = str(op.get("table") or "").split(".")[-1]

    def obj(target: str, name: str | None, of: str | None = None) -> list[dict[str, Any]]:
        name = (name or "").strip()
        return [{"target": target, "name": name, "table": of, "created": False}] if name else []

    if kind == "create_table":
        return obj("table", table) + [o for c in op["columns"] for o in obj("column", c["name"], table)]
    if kind == "add_column":
        return obj("column", op["column"]["name"], table)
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


def review(conn: Connection, *, sql: str | None = None, operations: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """As regras ligadas, quantos objetos cada uma conferiu e o que acusou. `error`: uma regra não rodou."""
    rules = lint_rules.load(conn).house
    out: dict[str, Any] = {"rules": [{**r, "checked": 0} for r in rules], "findings": [], "error": None}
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
