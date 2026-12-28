"""As regras da casa montadas na tela: a frase que vira o nome da regra e os exemplos de SQL.

Os exemplos passam pelo motor de verdade (app/checker/house.py) antes de ir para a tela: o que aparece como "passa" passa
mesmo, e o motivo do que "acusa" é o que a pessoa vai ler no check.
"""
from __future__ import annotations

from typing import Any

from .checker import house

NOUN = {"table": "tabela", "column": "coluna", "constraint": "constraint", "primary_key": "chave primária",
        "foreign_key": "chave estrangeira", "unique": "restrição única", "check": "check", "index": "índice",
        "view": "view", "function": "function", "trigger_function": "function de trigger", "procedure": "procedure",
        "trigger": "trigger", "sequence": "sequence", "schema": "schema", "type": "tipo", "any": "comando"}
MALE = {"check", "index", "trigger", "schema", "type", "any"}


def _join(xs: list[str], last: str = "e") -> str:
    return xs[0] if len(xs) == 1 else f"{', '.join(xs[:-1])} {last} {xs[-1]}"


def sentence(target: str, kind: str, params: dict[str, Any]) -> str:
    """A regra em português: é o nome dela na lista, no check e na requisição."""
    noun, every, none = NOUN[target], "Todo" if target in MALE else "Toda", "Nenhum" if target in MALE else "Nenhuma"
    if kind == "columns":
        cols = params["columns"]
        return f"{every} {noun} precisa ter {'a coluna' if len(cols) == 1 else 'as colunas'} {_join(cols)}"
    if kind == "has_pk":
        return f"{every} {noun} precisa ter chave primária"
    if kind == "has_comment":
        return f"{every} {noun} precisa ter comentário"
    if kind == "named":
        return f"{every} {noun} precisa ter o nome escrito"
    if kind == "no_star":
        return f"{none} {noun} pode usar SELECT *"
    if kind == "type_by_name":
        return f"{every} {noun} que termina em {params['suffix']} é {params['type']}"
    if kind == "no_types":
        return f"{none} {noun} pode usar {_join(params['types'], 'ou')}"
    if kind in ("blocks", "no_blocks"):
        items = [house.ITEM_LABEL.get(i, i) for i in params["items"]]
        return f"{every} {noun} precisa ter {_join(items)}" if kind == "blocks" else f"{none} {noun} pode ter {_join(items, 'ou')}"
    starts, tail = params.get("prefixes") or [], "a tabela" if params.get("with_table") else ""
    if not starts and not tail:
        return f"Nome de {noun} em minúsculas e _"
    return f"Nome de {noun} começa com " + " e ".join(x for x in (_join([f"{p}_" for p in starts], "ou") if starts else "", tail) if x)


def _table(columns: list[str], pk: bool = True) -> str:
    kinds = {"_at": "timestamptz", "_by": "bigint", "_id": "bigint"}
    lines = [f"  id bigint{' PRIMARY KEY' if pk else ''}"]
    lines += [f"  {c} {next((t for s, t in kinds.items() if c.endswith(s)), 'text')}" for c in columns if c != "id"]
    return "CREATE TABLE iam.pedido (\n" + ",\n".join(lines) + "\n);"


def _routine(target: str, name: str, items: list[str]) -> str:
    """Uma function, function de trigger ou procedure com os itens pedidos."""
    trigger = target == "trigger_function"
    head = {"function": f"CREATE FUNCTION iam.{name}()\nRETURNS int", "trigger_function": f"CREATE FUNCTION iam.{name}()\nRETURNS trigger",
            "procedure": f"CREATE PROCEDURE iam.{name}()"}[target]
    free = [i for i in items if i not in house.ITEMS]
    body = [f"  {i.strip().rstrip(';')};" for i in free]
    body += ["  EXECUTE 'DELETE FROM ' || alvo;"] if "dynamic_sql" in items else []
    body += ["  COMMIT;"] if "commit" in items else []
    body += ["  RETURN NEW;" if trigger else "  RETURN 1;" if target == "function" else "  DELETE FROM iam.sessao WHERE velha;"]
    body += ["EXCEPTION WHEN others THEN", "  RAISE;"] if "exception" in items else []
    return ("-- Explica o que faz\n" if "header_comment" in items else "") + head + " LANGUAGE plpgsql" \
        + ("\nSECURITY DEFINER" if "security_definer" in items else "") + ("\nSET search_path = iam" if "search_path" in items else "") \
        + " AS $$\nBEGIN\n" + "\n".join(body) + "\nEND $$;"


COMMANDS = {
    "grant_public": ("GRANT SELECT ON iam.member TO leitura;", "GRANT SELECT ON iam.member TO PUBLIC;"),
    "update_without_where": ("UPDATE iam.member SET ativo = true\nWHERE ativo IS NULL;", "UPDATE iam.member SET ativo = true;"),
    "delete_without_where": ("DELETE FROM iam.sessao\nWHERE expira_em < now();", "DELETE FROM iam.sessao;"),
    "truncate": ("DELETE FROM iam.sessao\nWHERE expira_em < now();", "TRUNCATE iam.sessao;"),
    "disable_trigger": ("ALTER TABLE iam.member\n  ADD apelido text;", "ALTER TABLE iam.member\n  DISABLE TRIGGER ALL;")}
CONSTRAINT_SQL = {"primary_key": "PRIMARY KEY (id)", "foreign_key": "FOREIGN KEY (member_id)\n  REFERENCES iam.member (id) NOT VALID",
                  "unique": "UNIQUE (numero)", "check": "CHECK (total >= 0) NOT VALID"}


def _named(target: str, name: str) -> str:
    """O comando que cria um objeto desse tipo com esse nome."""
    quoted = name if name == name.lower() else f'"{name}"'
    if target in CONSTRAINT_SQL:
        return f"ALTER TABLE iam.pedido\n  ADD CONSTRAINT {quoted}\n  {CONSTRAINT_SQL[target]};"
    if target in house.ROUTINES:
        return _routine(target, quoted, [])
    return {"table": f"CREATE TABLE iam.{quoted} (\n  id bigint PRIMARY KEY\n);", "column": f"ALTER TABLE iam.pedido\n  ADD {quoted} numeric;",
            "index": f"CREATE INDEX {quoted}\n  ON iam.pedido (numero);", "view": f"CREATE VIEW iam.{quoted} AS\nSELECT id FROM iam.member;",
            "trigger": f"CREATE TRIGGER {quoted}\nBEFORE UPDATE ON iam.pedido\nFOR EACH ROW EXECUTE FUNCTION iam.auditar();",
            "sequence": f"CREATE SEQUENCE iam.{quoted};", "schema": f"CREATE SCHEMA {quoted};",
            "type": f"CREATE TYPE iam.{quoted} AS ENUM\n  ('novo', 'pago');"}[target]


REST = {"table": "item", "column": "valor_total", "index": "numero", "foreign_key": "member", "unique": "numero", "check": "total",
        "view": "ativos", "function": "fechar", "trigger_function": "auditar", "procedure": "limpar", "trigger": "update",
        "sequence": "numero", "schema": "vendas", "type": "status", "primary_key": "id"}


def _build(target: str, kind: str, p: dict[str, Any]) -> tuple[str, str]:
    if kind == "columns":
        return _table(p["columns"], "id" not in p["columns"][-1:]), _table(p["columns"][:-1]).replace("  id bigint", "  codigo bigint") \
            if p["columns"][-1] == "id" else _table(p["columns"][:-1])
    if kind == "has_pk":
        return _table([]), _table([], pk=False)
    if kind == "has_comment":
        return _table([]) + "\nCOMMENT ON TABLE iam.pedido IS 'Pedidos';", _table([])
    if kind == "named":
        return _named("check", "ck_pedido_total"), f"ALTER TABLE iam.pedido\n  ADD {CONSTRAINT_SQL['check']};"
    if kind == "no_star":
        return "CREATE VIEW iam.ativos AS\nSELECT id, name FROM iam.member;", "CREATE VIEW iam.ativos AS\nSELECT * FROM iam.member;"
    add = "ALTER TABLE iam.pedido\n  ADD {} {};".format
    if kind == "type_by_name":
        name = "novo" + p["suffix"] if p["suffix"].startswith("_") else "novo_" + p["suffix"]
        return add(name, p["type"]), add(name, "integer" if house.norm_type(p["type"]) == "text" else "text")
    if kind == "no_types":
        banned = {house.norm_type(t) for t in p["types"]}
        return add("valor", next((t for t in ("numeric", "text", "bigint", "uuid", "date") if t not in banned), "jsonb")), add("valor", p["types"][-1])
    if kind in ("blocks", "no_blocks") and target == "any":
        return COMMANDS.get(p["items"][-1], ("SELECT 1;", p["items"][-1].strip().rstrip(";") + ";"))
    if kind == "blocks":
        return _routine(target, "exemplo", p["items"]), _routine(target, "exemplo", p["items"][:-1])
    if kind == "no_blocks":
        return _routine(target, "exemplo", []), _routine(target, "exemplo", p["items"][-1:])
    parts = [*(p.get("prefixes") or [])[:1], *(["pedido"] if p.get("with_table") else [])]
    if not (target == "primary_key" and p.get("with_table")):
        parts.append(REST[target])
    return _named(target, "_".join(parts)), _named(target, "NomeErrado")


def example(target: str, kind: str, params: dict[str, Any]) -> dict[str, str | None]:
    """Um SQL que passa, um que a regra acusa e o motivo. Nulos se o motor não confirmar (um texto solto estranho)."""
    ok, bad = _build(target, kind, params)
    rule = {"key": "casa-exemplo", "name": "", "target": target, "kind": kind, "params": params, "pattern": "", "message": "",
            "level": "warning"}
    fine, caught = house.inspect([rule], sql=ok), house.inspect([rule], sql=bad)
    if fine["findings"] or not fine["checked"].get("casa-exemplo") or not caught["findings"]:
        return {"ok": None, "bad": None, "why": None}
    return {"ok": ok, "bad": bad, "why": caught["findings"][0]["message"]}
