"""O ERD do banco do hub: por schema, as tabelas com o COMMENT de cada uma e um diagrama Mermaid,
lidos do banco depois das migrations.

    docker compose up -d hub-migrate          # o hub-db com o schema em dia
    docker compose exec -T hub-db psql -U "$HUB_DB_USER" -d "$HUB_DB_NAME" -Atc "$(python3 scripts/diagrams/erd.py --sql)" \\
        | python3 scripts/diagrams/erd.py --write docs/arquitetura/banco.md

Com --write, troca no arquivo só o trecho entre <!-- erd:inicio --> e <!-- erd:fim -->; sem ele, imprime o trecho.
Tabela nova que não está em SCHEMAS faz o script falhar: ponha-a no schema dela (e descreva-a em banco.md).
"""
import json
import re
import sys

# schema: (título, tabelas). Toda tabela entra em exatamente um, o mesmo do banco.
SCHEMAS = {
    "flow": ("requisição, check, versão e deploy", ["requests", "migrations", "check_runs", "decisions", "releases",
                                                    "deployments"]),
    "scope": ("escopos e bancos de destino", ["scopes", "baselines", "scope_schema", "target_databases"]),
    "auth": ("pessoas e acesso", ["users", "cargos", "user_permission_changes", "api_tokens", "jira_accounts"]),
    "drift": ("comparações e correções", ["drift_checks", "drift_fixes"]),
    "notify": ("alertas do Discord", ["alert_rules", "alert_events", "notifications", "dba_queue_reminders"]),
    "lint": ("regras do linter", ["lint_levels", "lint_house_rules", "lint_rule_changes"]),
    "local": ("ambientes locais", ["local_agents", "local_envs", "local_jobs"]),
    "hub": ("os processos do hub", ["process_heartbeats"]),
}

SQL = """
SELECT json_build_object(
  'columns', (SELECT json_agg(json_build_object('s', c.table_schema, 't', c.table_name, 'c', c.column_name,
                                                'type', c.udt_name, 'null', c.is_nullable = 'YES')
                              ORDER BY c.table_name, c.ordinal_position)
              FROM information_schema.columns c JOIN information_schema.tables t
                ON t.table_schema = c.table_schema AND t.table_name = c.table_name
              WHERE c.table_schema IN (@schemas) AND t.table_type = 'BASE TABLE'),
  'pk', (SELECT json_agg(json_build_object('t', tc.table_name, 'c', k.column_name))
         FROM information_schema.table_constraints tc
         JOIN information_schema.key_column_usage k ON k.constraint_name = tc.constraint_name
          AND k.table_schema = tc.table_schema
         WHERE tc.table_schema IN (@schemas) AND tc.constraint_type = 'PRIMARY KEY'),
  'fk', (SELECT json_agg(json_build_object('t', cl.relname, 'c', a.attname, 'ref', rcl.relname))
         FROM pg_constraint con
         JOIN pg_class cl ON cl.oid = con.conrelid
         JOIN pg_namespace n ON n.oid = cl.relnamespace AND n.nspname IN (@schemas)
         JOIN pg_class rcl ON rcl.oid = con.confrelid
         JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
         WHERE con.contype = 'f'),
  'comments', (SELECT json_object_agg(c.relname, json_build_object('kind', c.relkind, 's', n.nspname,
                                      'text', obj_description(c.oid, 'pg_class')))
               FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
               WHERE n.nspname IN (@schemas) AND c.relkind IN ('r', 'v'))
)
""".replace("@schemas", ", ".join(f"'{s}'" for s in SCHEMAS))

TYPES = {"int8": "bigint", "int4": "int", "int2": "smallint", "bool": "bool", "timestamptz": "timestamptz",
         "varchar": "varchar", "bpchar": "char", "float8": "float"}


def _type(udt: str) -> str:
    if udt.startswith("_"):
        return _type(udt[1:]) + "_array"
    return TYPES.get(udt, udt)


def _comment(schema: dict, name: str) -> str:
    text = (schema["comments"].get(name) or {}).get("text")
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") if text else text
    return text.replace("|", "\\|").replace("\n", " ") if text else "(sem COMMENT no banco)"


def mermaid(schema: dict) -> str:
    cols: dict[str, list[dict]] = {}
    for c in schema["columns"]:
        cols.setdefault(c["t"], []).append(c)
    pk = {(p["t"], p["c"]) for p in schema["pk"] or []}
    fks = schema["fk"] or []
    fk = {(f["t"], f["c"]) for f in fks}

    placed = {f"{s}.{t}" for s, (_, ts) in SCHEMAS.items() for t in ts}
    real = {f"{c['s']}.{c['t']}" for c in schema["columns"]}
    if placed != real:
        sys.exit(f"erd.py: ponha em SCHEMAS as tabelas novas {sorted(real - placed)} e tire as que não existem mais "
                 f"{sorted(placed - real)}")

    out = []
    for name, (title, tables) in SCHEMAS.items():
        mine = set(tables)
        rels = [f for f in fks if f["t"] in mine or f["ref"] in mine]
        rels = [f for f in rels if f["t"] in mine]          # a seta fica no schema da tabela que tem a FK
        # users é citada por quase toda tabela (quem pediu, quem fez): fora do schema dela, só a marca FK na coluna
        rels = [f for f in rels if f["ref"] != "users" or "users" in mine]
        out += [f"### `{name}`: {title}", "", "| Tabela | O que é |", "| --- | --- |"]
        out += [f"| `{t}` | {_comment(schema, t)} |" for t in tables]
        out += ["", "```mermaid", "erDiagram"]
        for t in tables:
            out.append(f"    {t} {{")
            for c in cols[t]:
                keys = ",".join(k for k, on in (("PK", (t, c["c"]) in pk), ("FK", (t, c["c"]) in fk)) if on)
                out.append(f"        {_type(c['type'])} {c['c']}{' ' + keys if keys else ''}")
            out.append("    }")
        for f in sorted(rels, key=lambda f: (f["ref"], f["t"], f["c"])):
            nullable = next(c["null"] for c in cols[f["t"]] if c["c"] == f["c"])
            left = "|o" if nullable else "||"
            out.append(f'    {f["ref"]} {left}--o{{ {f["t"]} : {f["c"]}')
        out += ["```", ""]
    views = sorted(n for n, c in schema["comments"].items() if c["kind"] == "v")
    out += ["### Views", "", "| View | O que é |", "| --- | --- |"]
    out += [f"| `{schema['comments'][v]['s']}.{v}` | {_comment(schema, v)} |" for v in views]
    return "\n".join(out).rstrip("\n") + "\n"


def write(path: str, block: str) -> None:
    text = open(path, encoding="utf-8").read()
    new, n = re.subn(r"(<!-- erd:inicio -->\n).*?(<!-- erd:fim -->)", lambda m: m.group(1) + "\n" + block + "\n"
                     + m.group(2), text, flags=re.S)
    if n != 1:
        sys.exit(f"erd.py: {path} precisa ter um trecho <!-- erd:inicio --> ... <!-- erd:fim -->")
    open(path, "w", encoding="utf-8").write(new)


if __name__ == "__main__":
    if "--sql" in sys.argv:
        print(" ".join(SQL.split()))
        sys.exit()
    block = mermaid(json.loads(sys.stdin.read()))
    if "--write" in sys.argv:
        write(sys.argv[sys.argv.index("--write") + 1], block)
    else:
        print(block, end="")
