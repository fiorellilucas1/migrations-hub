"""Gestão → Linter: o nível das regras prontas e as regras da casa. Só gestor (`can_manage_users`), menos o review.

- `GET /lint/rules`: as regras prontas (Squawk e `irreversible`) e as da casa, com o nível de cada uma.
- `PATCH /lint/rules`: vários níveis de uma vez, numa transação (tudo ou nada).
- `POST /lint/house-rules`, `PUT|DELETE /lint/house-rules/{key}`: as regras da casa.
- `POST /lint/example`: a frase de uma regra montada na tela e um SQL que passa e um que ela acusa.
- `POST /lint/test`: roda uma regra da casa (salva ou não) num SQL de exemplo, sem gravar nada.
- `POST /lint/review`: os padrões do time conferidos no que está sendo pedido (tela de requisição). Qualquer pessoa
  logada: é quem escreve a migration que precisa ver as regras.

Vale para os próximos checks; os já feitos ficam como estão. Toda mudança vai para `lint.lint_rule_changes`.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from psycopg import Connection
from psycopg.types.json import Jsonb

from .. import lint_guided, lint_rules, standards
from ..auth import current_user, require_manager
from ..db import get_conn
from ..checker import house
from ..schemas import HouseRuleExample, HouseRuleIn, HouseRuleTest, LintLevelsPatch, LintReview
from .users import _cargo_key as slug_key

router = APIRouter(prefix="/lint", tags=["lint"])

FIELDS = ("name", "target", "kind", "params", "pattern", "message", "level")
HOUSE = f"""SELECT {', '.join(f'r.{c}' for c in ('key', *FIELDS))}, r.updated_at, u.github_login AS updated_by_login
            FROM lint_house_rules r LEFT JOIN users u ON u.id = r.updated_by"""


def _log(conn: Connection, user, key: str, old: dict[str, Any] | None, new: dict[str, Any] | None) -> None:
    conn.execute("INSERT INTO lint_rule_changes (rule_key, old, new, changed_by) VALUES (%s, %s, %s, %s)",
                 (key, None if old is None else Jsonb(old), None if new is None else Jsonb(new), user["id"]))


def _all(conn: Connection) -> dict[str, Any]:
    changed = {r["rule_key"]: r for r in conn.execute(
        """SELECT l.rule_key, l.level, l.updated_at, u.github_login FROM lint_levels l
           LEFT JOIN users u ON u.id = l.updated_by""").fetchall()}
    builtin = []
    for group, rules in lint_rules.GROUPS.items():
        for key, title, default in rules:
            c = changed.get(key)
            builtin.append({"key": key, "group": group, "title": title, "default_level": default,
                            "level": c["level"] if c else default, "levels": list(lint_rules.allowed(key)),
                            "updated_at": c["updated_at"] if c else None,
                            "updated_by_login": c["github_login"] if c else None})
    return {"builtin": builtin, "house": conn.execute(f"{HOUSE} ORDER BY r.target, lower(r.name)").fetchall()}


def _house(conn: Connection, key: str) -> dict[str, Any]:
    row = conn.execute(f"SELECT key, {', '.join(FIELDS)} FROM lint_house_rules WHERE key = %s FOR UPDATE",
                       (key,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Regra '{key}' não encontrada.")
    return row


def _valid(body: HouseRuleIn, *, named: bool = True) -> dict[str, Any]:
    """A regra conferida (400 com o motivo). Na montada na tela, o nome é a frase dela."""
    rule = {**body.model_dump(), "name": body.name.strip(), "message": body.message.strip()}
    if rule["kind"] in house.GUIDED:
        rule |= {"params": rule["params"] or {}, "pattern": ""}
        problem = house.guided_problem(rule["target"], rule["kind"], rule["params"])
        if not problem:
            rule["name"] = lint_guided.sentence(rule["target"], rule["kind"], rule["params"])
            if len(rule["name"]) > 300:
                problem = "A regra ficou grande demais. Divida em duas."
    elif rule["target"] == "constraint":
        problem = "Escolha o tipo de constraint para usar expressão regular."
    else:
        rule["params"] = None
        problem = ("Dê um nome para a regra." if named and not rule["name"] else "Escreva a expressão." if not rule["pattern"]
                   else house.problem(rule["target"], rule["kind"], rule["pattern"]))
    if problem:
        raise HTTPException(400, problem)
    return rule


def _db(rule: dict[str, Any], field: str) -> Any:
    return Jsonb(rule[field]) if field == "params" and rule[field] is not None else rule[field]


def _checked(conn: Connection, body: HouseRuleIn, key: str | None = None) -> dict[str, Any]:
    rule = _valid(body)
    if conn.execute("SELECT 1 FROM lint_house_rules WHERE lower(name) = lower(%s) AND key IS DISTINCT FROM %s",
                    (rule["name"], key)).fetchone():
        raise HTTPException(409, f"Já existe uma regra chamada '{rule['name']}'.")
    return rule


@router.get("/rules")
def list_rules(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    return _all(conn)


@router.patch("/rules")
def patch_levels(body: LintLevelsPatch, user=Depends(require_manager),
                 conn: Connection = Depends(get_conn, scope="function")):
    keys = [c.key for c in body.changes]
    if len(set(keys)) != len(keys):
        raise HTTPException(400, "Cada regra aparece uma vez só em changes.")
    for c in sorted(body.changes, key=lambda c: c.key):
        if c.key not in lint_rules.DEFAULTS:
            old = _house(conn, c.key)["level"]
            if old != c.level:
                conn.execute("UPDATE lint_house_rules SET level = %s, updated_by = %s, updated_at = now() WHERE key = %s",
                             (c.level, user["id"], c.key))
                _log(conn, user, c.key, {"level": old}, {"level": c.level})
            continue
        if c.level not in lint_rules.allowed(c.key):
            raise HTTPException(400, f"A regra '{c.key}' não aceita o nível '{c.level}'.")
        row = conn.execute("SELECT level FROM lint_levels WHERE rule_key = %s FOR UPDATE", (c.key,)).fetchone()
        old = row["level"] if row else lint_rules.DEFAULTS[c.key]
        if old != c.level:
            conn.execute("""INSERT INTO lint_levels (rule_key, level, updated_by) VALUES (%s, %s, %s)
                            ON CONFLICT (rule_key) DO UPDATE SET level = EXCLUDED.level,
                              updated_by = EXCLUDED.updated_by, updated_at = now()""", (c.key, c.level, user["id"]))
            _log(conn, user, c.key, {"level": old}, {"level": c.level})
    return _all(conn)


@router.post("/house-rules", status_code=201)
def create_house_rule(body: HouseRuleIn, user=Depends(require_manager),
                      conn: Connection = Depends(get_conn, scope="function")):
    rule = _checked(conn, body)
    taken = {r["key"].removeprefix("casa-") for r in conn.execute("SELECT key FROM lint_house_rules").fetchall()}
    key = "casa-" + slug_key(rule["name"], taken)
    conn.execute(f"""INSERT INTO lint_house_rules (key, {', '.join(FIELDS)}, updated_by)
                     VALUES (%s, {', '.join(['%s'] * len(FIELDS))}, %s)""",
                 [key, *(_db(rule, f) for f in FIELDS), user["id"]])
    _log(conn, user, key, None, rule)
    return conn.execute(f"{HOUSE} WHERE r.key = %s", (key,)).fetchone()


@router.put("/house-rules/{key}")
def update_house_rule(key: str, body: HouseRuleIn, user=Depends(require_manager),
                      conn: Connection = Depends(get_conn, scope="function")):
    old = _house(conn, key)
    rule = _checked(conn, body, key)
    changed = [f for f in FIELDS if rule[f] != old[f]]
    if changed:
        conn.execute(f"""UPDATE lint_house_rules SET {', '.join(f'{f} = %s' for f in changed)}, updated_by = %s,
                         updated_at = now() WHERE key = %s""", [*(_db(rule, f) for f in changed), user["id"], key])
        _log(conn, user, key, {f: old[f] for f in changed}, {f: rule[f] for f in changed})
    return conn.execute(f"{HOUSE} WHERE r.key = %s", (key,)).fetchone()


@router.delete("/house-rules/{key}", status_code=204)
def delete_house_rule(key: str, user=Depends(require_manager),
                      conn: Connection = Depends(get_conn, scope="function")):
    old = _house(conn, key)
    conn.execute("DELETE FROM lint_house_rules WHERE key = %s", (key,))
    _log(conn, user, key, {f: old[f] for f in FIELDS}, None)
    return Response(status_code=204)


@router.post("/test")
def test_house_rule(body: HouseRuleTest, user=Depends(require_manager)):
    """`matched`: quantos objetos (ou comandos, no alvo `any`) a regra conferiu. Zero: o SQL não tem o que conferir."""
    rule = {**_valid(body.rule, named=False), "key": "casa-teste"}
    if rule["level"] == "off":
        rule["level"] = "warning"
    try:
        result = house.inspect([rule], sql=body.sql)
    except house.HouseRulesError as e:
        raise HTTPException(400, str(e)) from e
    return {"matched": result["checked"][rule["key"]], "findings": result["findings"]}


@router.post("/example")
def example(body: HouseRuleExample, user=Depends(require_manager)):
    problem = house.guided_problem(body.target, body.kind, body.params)
    if problem:
        raise HTTPException(400, problem)
    return {"name": lint_guided.sentence(body.target, body.kind, body.params),
            **lint_guided.example(body.target, body.kind, body.params)}


@router.post("/review")
def review_request(body: LintReview, user=Depends(current_user),
                   conn: Connection = Depends(get_conn, scope="function")):
    ops = None if body.operations is None else [o.model_dump() for o in body.operations]
    return standards.review(conn, sql=body.sql, operations=ops)
