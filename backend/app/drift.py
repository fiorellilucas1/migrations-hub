"""Drift: o que a foto de um banco de destino tem diferente do esperado (baseline + versões aplicadas nele).

Puro, sem banco: recebe dois `pg_dump --schema-only` em SQL puro e devolve uma diferença por objeto.

1. `parse`: quebra o dump nos blocos que o pg_dump marca com `-- Name: x; Type: y; Schema: z`.
2. Agrupa: tudo que pertence a uma tabela (constraints, índices, defaults, triggers, identity, comentários de
   coluna) fica no grupo da tabela (`schema.tabela`). Os outros objetos (view, função, sequence, tipo, schema,
   extensão) são um grupo cada.
3. Compara grupo a grupo: `extra` (só no banco), `missing` (só no esperado) ou `changed`.
4. Gera dois SQLs por item: `accept_sql` leva o esperado até a foto (vira a requisição de drift aceito) e
   `revert_sql` leva a foto até o esperado (a correção pontual no banco). Tabela com coluna mudada vira
   `ALTER TABLE` coluna a coluna; função, `CREATE OR REPLACE`; o resto (view inclusive), `DROP` + o DDL do outro lado.
   Tipo de objeto que não sabemos desfazer deixa o SQL nulo, para o DBA escrever.
"""
from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field, replace

from .checker.schema import canonical, normalize

_HEADER = re.compile(r"^-- Name: (?P<name>.+?); Type: (?P<type>[A-Z ]+?); Schema: (?P<schema>[^;]+?); Owner: .*$")
_CONTROL = ("databasechangelog", "databasechangeloglock")
_ALTER_TABLE = re.compile(r"^ALTER TABLE (?:ONLY )?(?P<table>[\w\"$]+\.[\w\"$]+)", re.M)
_INDEX_ON = re.compile(r"\bON (?:ONLY )?(?P<table>[\w\"$]+\.[\w\"$]+)")
_IDENT = re.compile(r"^[a-z_][a-z0-9_$]*$")
# Objetos presos a uma tabela: o nome no cabeçalho começa com o nome da tabela ("member pk_member").
_TABLE_PREFIXED = {"CONSTRAINT", "FK CONSTRAINT", "DEFAULT", "TRIGGER", "RULE", "POLICY", "CHECK CONSTRAINT"}


class Unsupported(Exception):
    """Não sabemos gerar o SQL desse objeto: o DBA escreve."""


@dataclass(frozen=True)
class Block:
    type: str
    schema: str | None
    name: str
    ddl: str
    pos: int = 0

    @property
    def id(self) -> tuple[str, str]:
        return (self.type, self.name)


@dataclass
class Group:
    key: str                      # schema.objeto
    type: str                     # TABLE, VIEW, FUNCTION...
    blocks: list[Block] = field(default_factory=list)


@dataclass(frozen=True)
class Item:
    object_key: str
    object_type: str
    kind: str                     # extra | missing | changed | renamed (tabela)
    photo_ddl: str | None
    expected_ddl: str | None
    accept_sql: str | None
    revert_sql: str | None
    renamed: list[str] = field(default_factory=list)   # colunas renomeadas: "antigo → novo"
    cascade: list[str] = field(default_factory=list)   # o que mudou junto, por causa da raiz (para mostrar)
    members: list[str] = field(default_factory=list)   # grupos com blocos neste conjunto (a raiz primeiro)


def q(name: str) -> str:
    """Identificador como o pg_dump escreve: sem aspas se for simples."""
    if _IDENT.match(name):
        return name
    return '"' + name.replace('"', '""') + '"'


def _clean(lines: list[str]) -> str:
    while lines and (not lines[0].strip() or lines[0].strip() == "--"):
        lines.pop(0)
    while lines and (not lines[-1].strip() or lines[-1].strip() == "--"
                     or lines[-1].startswith("-- PostgreSQL database dump complete")):
        lines.pop()
    return "\n".join(lines).strip()


def parse(dump: str) -> list[Block]:
    """Os blocos do dump, na ordem dele, sem as tabelas de controle do Liquibase."""
    blocks: list[Block] = []
    current: dict | None = None
    lines: list[str] = []

    def close():
        if current is None:
            return
        ddl = _clean(lines)
        if ddl and not any(c in current["name"].split() or c in ddl.split("\n")[0] for c in _CONTROL):
            blocks.append(Block(current["type"], current["schema"], current["name"], ddl, len(blocks)))

    for line in normalize(dump, keep_bodies=True).splitlines():
        m = _HEADER.match(line)
        if m:
            close()
            schema = m.group("schema")
            current = {"type": m.group("type").strip(), "schema": None if schema == "-" else schema,
                       "name": m.group("name")}
            lines = []
        elif current is not None:
            lines.append(line)
    close()
    return blocks


def _table_of(b: Block) -> str | None:
    """`schema.tabela` dona do bloco, ou None se o bloco não pertence a uma tabela."""
    if b.type in ("TABLE", "TABLE ATTACH"):
        return f"{b.schema}.{b.name}" if b.type == "TABLE" else None
    if b.type in _TABLE_PREFIXED and b.schema:
        return f"{b.schema}.{b.name.split(' ', 1)[0]}"
    if b.type == "INDEX":
        m = _INDEX_ON.search(b.ddl)
        return m.group("table").replace('"', "") if m else None
    if b.type == "COMMENT":
        m = re.match(r"^(COLUMN|TABLE) ([\w$\"]+)", b.name)
        if m and b.schema:
            return f"{b.schema}.{m.group(2).split('.')[0]}"
        return None
    if b.type in ("SEQUENCE", "SEQUENCE OWNED BY"):
        m = _ALTER_TABLE.match(b.ddl)          # identity: ALTER TABLE ... ADD GENERATED ... AS IDENTITY
        if m:
            return m.group("table").replace('"', "")
        m = re.search(r"OWNED BY ([\w$\"]+\.[\w$\"]+)\.", b.ddl)
        if b.type == "SEQUENCE OWNED BY" and m:
            return m.group(1).replace('"', "")
    return None


_OWNED_BY = re.compile(r"^ALTER SEQUENCE (?P<seq>[\w$\"]+\.[\w$\"]+) OWNED BY (?P<table>[\w$\"]+\.[\w$\"]+)\.")


def _owners(blocks: list[Block]) -> dict[str, str]:
    """Objetos soltos no dump que são de uma tabela: a sequence de um serial (`OWNED BY`) e o índice de partição
    anexado ao índice da tabela-mãe (`INDEX ATTACH`). Nome (schema.objeto) → schema.tabela."""
    out: dict[str, str] = {}
    index_table: dict[str, str] = {}
    for b in blocks:
        if b.type == "SEQUENCE OWNED BY":
            m = _OWNED_BY.match(b.ddl)
            if m:
                out[m.group("seq").replace('"', "")] = m.group("table").replace('"', "")
        elif b.type in ("INDEX", "CONSTRAINT") and b.schema:      # PK e UNIQUE também têm índice
            t = _table_of(b)
            if t:
                index_table[f"{b.schema}.{b.name.split(' ')[-1]}"] = t
    for b in blocks:
        if b.type == "INDEX ATTACH" and b.schema and f"{b.schema}.{b.name}" in index_table:
            out[f"{b.schema}.{b.name}"] = index_table[f"{b.schema}.{b.name}"]
    return out


def group(blocks: list[Block]) -> dict[str, Group]:
    groups: dict[str, Group] = {}
    owners = _owners(blocks)
    for b in blocks:
        table = _table_of(b)
        if table is None and b.type in ("SEQUENCE", "INDEX ATTACH") and b.schema:
            table = owners.get(f"{b.schema}.{b.name}")
        if table:
            g = groups.setdefault(table, Group(table, "TABLE"))
        else:
            name = b.name.split(" ", 1)[1] if b.type == "COMMENT" and " " in b.name else b.name
            key = f"{b.schema}.{name}" if b.schema else name
            g = groups.setdefault(key, Group(key, "COMMENT" if b.type == "COMMENT" else b.type))
            if g.type == "COMMENT" and b.type != "COMMENT":
                g.type = b.type
        g.blocks.append(b)
    return groups


def _split_top(text: str) -> list[str]:
    """Separa por vírgula no nível de cima: ignora vírgulas dentro de aspas, parênteses e colchetes."""
    parts, depth, quote, cur = [], 0, False, []
    for ch in text:
        if ch == "'":
            quote = not quote
        elif not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]":
            depth -= 1
        if ch == "," and depth == 0 and not quote:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur).strip())
    return parts


def _close(text: str, start: int) -> int | None:
    """Índice do ']' que fecha o '[' em `start` (respeita aspas e aninhamento)."""
    depth, quote = 0, False
    for i in range(start, len(text)):
        ch = text[i]
        if ch == "'":
            quote = not quote
        elif not quote and ch in "([":
            depth += 1
        elif not quote and ch in ")]":
            depth -= 1
            if depth == 0:
                return i if ch == "]" else None
    return None


_ARRAY_CAST = re.compile(r"\)::((?:[\w\"]+\.)?[\w\" ]+?(?:\(\d+(?:,\d+)?\))?)\[\]")


def equivalent_form(text: str) -> str:
    """Forma para comparar expressões que o Postgres guarda de jeitos diferentes conforme foram escritas.

    `(ARRAY['a'::varchar, 'b'::varchar])::text[]` e `ARRAY[('a'::varchar)::text, ('b'::varchar)::text]` são a mesma
    lista (o `IN (...)` de um CHECK criado pelo ORM × o mesmo CHECK restaurado de um dump). Fica a segunda forma.
    """
    out, i = [], 0
    while True:
        j = text.find("(ARRAY[", i)
        if j < 0:
            break
        k = _close(text, j + 6)
        m = _ARRAY_CAST.match(text, k + 1) if k is not None else None
        if m is None:
            out.append(text[i:j + 1])
            i = j + 1
            continue
        items = _split_top(text[j + 7:k])
        out.append(text[i:j])
        out.append("ARRAY[" + ", ".join(f"({it})::{m.group(1)}" for it in items) + "]")
        i = m.end()
    out.append(text[i:])
    return "".join(out)


def _same(a: Block, b: Block) -> bool:
    if a.type == "TABLE":
        return canonical(equivalent_form(a.ddl)) == canonical(equivalent_form(b.ddl))
    return equivalent_form(a.ddl) == equivalent_form(b.ddl)


# --- SQL ------------------------------------------------------------------------

def _split_table(table: str) -> tuple[str, str]:
    s, t = table.split(".", 1)
    return s, t


def _drop(b: Block, table: str | None) -> str:
    s = q(b.schema) + "." if b.schema else ""
    t = b.type
    if t == "TABLE":
        return f"DROP TABLE {s}{q(b.name)};"
    if t in ("VIEW", "MATERIALIZED VIEW", "SEQUENCE", "TYPE", "DOMAIN", "INDEX"):
        if t == "SEQUENCE" and _ALTER_TABLE.match(b.ddl):
            col = re.search(r"ALTER COLUMN ([\w$\"]+) ADD GENERATED", b.ddl)
            if not col:
                raise Unsupported(b.ddl)
            return f"ALTER TABLE {_ALTER_TABLE.match(b.ddl).group('table')} ALTER COLUMN {col.group(1)} DROP IDENTITY;"
        return f"DROP {t} {s}{q(b.name)};"
    if t in ("FUNCTION", "PROCEDURE", "AGGREGATE"):
        fn, _, args = b.name.partition("(")
        return f"DROP {t} {s}{q(fn)}({args};"
    if t == "SCHEMA":
        return f"DROP SCHEMA {q(b.name)};"
    if t == "EXTENSION":
        return f"DROP EXTENSION {q(b.name)};"
    if t in ("CONSTRAINT", "FK CONSTRAINT", "CHECK CONSTRAINT"):
        tname, cname = b.name.split(" ", 1)
        return f"ALTER TABLE {s}{q(tname)} DROP CONSTRAINT {q(cname)};"
    if t in ("TRIGGER", "RULE", "POLICY"):
        tname, oname = b.name.split(" ", 1)
        return f"DROP {t} {q(oname)} ON {s}{q(tname)};"
    if t == "DEFAULT":
        tname, col = b.name.split(" ", 1)
        return f"ALTER TABLE {s}{q(tname)} ALTER COLUMN {q(col)} DROP DEFAULT;"
    if t == "COMMENT":
        return re.sub(r"\sIS\s.*;\s*$", " IS NULL;", b.ddl, flags=re.S)
    if t == "SEQUENCE OWNED BY":
        return ""                              # sai junto com a sequence
    if t == "ROW SECURITY":
        return f"ALTER TABLE {s}{q(b.name)} DISABLE ROW LEVEL SECURITY;"
    if t == "STATISTICS":
        return f"DROP STATISTICS {s}{q(b.name)};"
    if t == "TABLE ATTACH":
        m = re.match(r"ALTER TABLE (?:ONLY )?(\S+) ATTACH PARTITION (\S+)", b.ddl)
        if not m:
            raise Unsupported(b.ddl)
        return f"ALTER TABLE {m[1]} DETACH PARTITION {m[2]};"
    if t == "INDEX ATTACH":
        return f"-- o índice {s}{q(b.name)} sai junto com o da tabela-mãe"
    raise Unsupported(t)


_COL = re.compile(r"^\s+(?P<name>\"[^\"]+\"|[\w$]+) (?P<def>.+?),?$")
_CUT = re.compile(r" (COLLATE|DEFAULT|NOT NULL|GENERATED|CONSTRAINT) ")
_COLLATE = re.compile(r" COLLATE ((?:[\w$]+\.)?(?:\"[^\"]+\"|[\w$]+))")
_OPTIONS = re.compile(r"^WITH \((?P<options>.*)\);?$", re.M)
_REPLICA = re.compile(r"^ALTER TABLE (?:ONLY )?\S+ REPLICA IDENTITY (?P<value>.+);$", re.M)
_COLUMN_SETTING = re.compile(r"^ALTER TABLE (?:ONLY )?\S+ ALTER COLUMN (?P<col>\"[^\"]+\"|[\w$]+) "
                             r"SET (?P<what>STATISTICS|STORAGE) (?P<value>\w+);$", re.M)


def _table_settings(table: str, before: str, after: str) -> list[str]:
    """LOGGED, parâmetros (fillfactor, autovacuum), REPLICA IDENTITY, STATISTICS e STORAGE que mudam."""
    out = []
    unlogged = [d.startswith("CREATE UNLOGGED TABLE ") for d in (before, after)]
    if unlogged[0] != unlogged[1]:
        out.append(f"ALTER TABLE {table} SET {'UNLOGGED' if unlogged[1] else 'LOGGED'};")

    def options(ddl: str) -> dict[str, str]:
        m = _OPTIONS.search(ddl)
        return dict(x.split("=", 1) for x in _split_top(m["options"])) if m else {}
    a, b = options(before), options(after)
    if changed := [f"{k}={v}" for k, v in b.items() if a.get(k) != v]:
        out.append(f"ALTER TABLE {table} SET ({', '.join(changed)});")
    if gone := [k for k in a if k not in b]:
        out.append(f"ALTER TABLE {table} RESET ({', '.join(gone)});")

    ra, rb = (m["value"] if (m := _REPLICA.search(d)) else "DEFAULT" for d in (before, after))
    if ra != rb:
        out.append(f"ALTER TABLE {table} REPLICA IDENTITY {rb};")

    sa, sb = ({(m["col"], m["what"]): m["value"] for m in _COLUMN_SETTING.finditer(d)} for d in (before, after))
    for col, what in sorted(sa.keys() | sb.keys()):
        if sa.get((col, what)) != sb.get((col, what)) and col in _columns(after):
            value = sb.get((col, what), "-1" if what == "STATISTICS" else "DEFAULT")
            out.append(f"ALTER TABLE {table} ALTER COLUMN {col} SET {what} {value};")
    return out


def _columns(ddl: str) -> dict[str, dict[str, str | bool | None]]:
    cols: dict[str, dict] = {}
    body = ddl.split("(", 1)[1].rsplit(")", 1)[0] if "(" in ddl else ""
    for line in body.splitlines():
        m = _COL.match(line)
        if not m or m.group("name").upper() == "CONSTRAINT":
            continue
        d = " " + m.group("def") + " "
        cut = _CUT.search(d)
        type_ = (d[:cut.start()] if cut else d).strip()
        default = re.search(r" DEFAULT (.+?)(?= NOT NULL | GENERATED | CONSTRAINT |\s*$)", d)
        collate = _COLLATE.search(d)
        cols[m.group("name")] = {"type": type_, "collate": collate.group(1) if collate else None,
                                 "default": default.group(1).strip() if default else None,
                                 "not_null": " NOT NULL " in d, "def": m.group("def").strip()}
    return cols


def rename_pairs(a: dict[str, dict], b: dict[str, dict]) -> dict[str, str]:
    """Colunas renomeadas de `a` para `b`: a que sumiu e a que apareceu na mesma posição, com a mesma definição."""
    pos_a, pos_b = list(a), list(b)
    renamed: dict[str, str] = {}
    for i, name in enumerate(pos_a):
        if name in b or i >= len(pos_b):
            continue
        cand = pos_b[i]
        if cand not in a and cand not in renamed.values() and b[cand]["def"] == a[name]["def"]:
            renamed[name] = cand
    return renamed


_CONSTRAINT_LINE = re.compile(r"^\s+CONSTRAINT (?P<name>\"[^\"]+\"|[\w$]+) (?P<def>.+?),?$")


def _inline_constraints(ddl: str) -> dict[str, str]:
    """Constraints escritas dentro do CREATE TABLE (o pg_dump põe ali os CHECK): nome → definição."""
    body = ddl.split("(", 1)[1].rsplit(")", 1)[0] if "(" in ddl else ""
    return {m.group("name"): m.group("def").strip() for m in map(_CONSTRAINT_LINE.match, body.splitlines()) if m}


def _alter_columns(table: str, before: str, after: str) -> list[str]:
    """Colunas e constraints internas que mudam de `before` para `after`. Ordem: sai constraint, colunas, entra
    constraint. Coluna que sumiu e coluna que apareceu na mesma posição, com a mesma definição, é renomeação."""
    a, b = _columns(before), _columns(after)
    ca, cb = _inline_constraints(before), _inline_constraints(after)
    out = [f"ALTER TABLE {table} DROP CONSTRAINT {n};" for n, d in ca.items()
           if n not in cb or equivalent_form(cb[n]) != equivalent_form(d)]
    renamed = rename_pairs(a, b)
    for old, new in renamed.items():
        out.append(f"ALTER TABLE {table} RENAME COLUMN {old} TO {new};")
    for name in a:
        if name not in b and name not in renamed:
            out.append(f"ALTER TABLE {table} DROP COLUMN {name};")
    for name, c in b.items():
        if name in renamed.values():
            continue
        if name not in a:
            out.append(f"ALTER TABLE {table} ADD COLUMN {name} {c['def']};")
            continue
        old = a[name]
        collate = f" COLLATE {c['collate']}" if c["collate"] else ""
        if old["type"] != c["type"]:
            out.append(f"ALTER TABLE {table} ALTER COLUMN {name} TYPE {c['type']}{collate} "
                       f"USING {name}::{c['type']};")
        elif old["collate"] != c["collate"]:
            collate = collate or ' COLLATE pg_catalog."default"'
            out.append(f"ALTER TABLE {table} ALTER COLUMN {name} TYPE {c['type']}{collate};")
        if old["default"] != c["default"]:
            out.append(f"ALTER TABLE {table} ALTER COLUMN {name} "
                       + (f"SET DEFAULT {c['default']};" if c["default"] else "DROP DEFAULT;"))
        if old["not_null"] != c["not_null"]:
            out.append(f"ALTER TABLE {table} ALTER COLUMN {name} {'SET' if c['not_null'] else 'DROP'} NOT NULL;")
    out += [f"ALTER TABLE {table} ADD CONSTRAINT {n} {d};" for n, d in cb.items()
            if n not in ca or equivalent_form(ca[n]) != equivalent_form(d)]
    out += _table_settings(table, before, after)
    return out


def _replace(b: Block) -> str:
    # View muda com DROP + CREATE: o CREATE OR REPLACE não tira nem reordena colunas.
    return re.sub(r"^CREATE (FUNCTION|PROCEDURE)", r"CREATE OR REPLACE \1", b.ddl)


Plan = tuple[list[str], list[str], list[str]]   # (sai, muda, entra)


_ENUM = re.compile(r"^CREATE TYPE (?P<name>\S+) AS ENUM \((?P<labels>.*)\);$", re.S)


def _enum_change(src: Block, dst: Block) -> list[str] | None:
    """Os ALTER TYPE que levam o enum `src` ao `dst`: valores a mais (ADD VALUE) ou um valor com outro nome (RENAME
    VALUE). None: não é enum. Unsupported: tirar ou reordenar valor o Postgres não faz."""
    a, b = _ENUM.match(src.ddl), _ENUM.match(dst.ddl)
    if not a or not b:
        return None
    old, new = _split_top(a["labels"].strip()), _split_top(b["labels"].strip())
    if len(old) == len(new):
        changed = [(o, n) for o, n in zip(old, new) if o != n]
        if len(changed) == 1 and changed[0][1] not in old:
            return [f"ALTER TYPE {a['name']} RENAME VALUE {changed[0][0]} TO {changed[0][1]};"]
    if [x for x in new if x in old] != old:
        raise Unsupported("enum sem um dos valores")
    out = []
    for i, label in enumerate(new):
        if label not in old:
            where = f"AFTER {new[i - 1]}" if i else f"BEFORE {old[0]}"
            out.append(f"ALTER TYPE {a['name']} ADD VALUE {label} {where};")
    return out


def _signature(ddl: str) -> str:
    """A primeira linha do CREATE FUNCTION: parâmetros e retorno. O CREATE OR REPLACE não muda nenhum dos dois."""
    return ddl.split("\n", 1)[0]


def plan(src: list[Block], dst: list[Block], gtype: str, key: str) -> Plan:
    """SQL que leva um banco com os blocos `src` (deste grupo) a ter os blocos `dst`, em três etapas: o que sai
    (na ordem reversa do dump), o que muda (colunas) e o que entra (na ordem do dump). Levanta Unsupported."""
    s, d = {b.id: b for b in src}, {b.id: b for b in dst}
    table_src = next((b for b in src if b.type == "TABLE"), None)
    table_dst = next((b for b in dst if b.type == "TABLE"), None)
    if gtype == "TABLE" and table_src and not table_dst:
        return [_drop(table_src, key)], [], []                         # a tabela sai: leva tudo junto
    if gtype == "TABLE" and table_dst and not table_src:
        order = {"TABLE ATTACH": 1, "INDEX ATTACH": 2}
        return [], [], [b.ddl for b in sorted(dst, key=lambda b: (order.get(b.type, 0), b.pos))]
    drops, alters, creates = [], [], []
    # Mesmo objeto dos dois lados (ou blocos presos a uma tabela que existe dos dois lados). Ordem: sai o que
    # depende de coluna (índice, constraint, trigger), depois as colunas mudam, depois entra o que é novo.
    for bid, b in sorted(s.items(), key=lambda kv: -kv[1].pos):
        if b.type == "TABLE":
            continue
        if bid in d and not _same(b, d[bid]):
            if b.type == "TYPE" and _enum_change(b, d[bid]) is not None:
                continue                                   # muda no lugar, abaixo
            if b.type == "FUNCTION" and _signature(b.ddl) != _signature(d[bid].ddl):
                drops.append(_drop(b, key))
                continue
        if b.type == "INDEX" and ("INDEX ATTACH", b.name) in s and ("INDEX ATTACH", b.name) not in d:
            continue                                       # preso ao índice da tabela-mãe: não sai sozinho
        if bid not in d or (not _same(b, d[bid]) and b.type not in ("FUNCTION", "PROCEDURE")):
            drop = _drop(b, key)
            if drop:
                drops.append(drop)
    if table_src and table_dst and not _same(table_src, table_dst):
        sch, tbl = _split_table(key)
        alters += _alter_columns(f"{q(sch)}.{q(tbl)}", table_src.ddl, table_dst.ddl)
    for bid, b in sorted(d.items(), key=lambda kv: kv[1].pos):
        if b.type == "TABLE":
            continue
        if bid not in s:
            creates.append(b.ddl)
        elif not _same(s[bid], b):
            if b.type == "TYPE" and (changes := _enum_change(s[bid], b)) is not None:
                alters += changes
            elif b.type == "FUNCTION" and _signature(s[bid].ddl) != _signature(b.ddl):
                creates.append(b.ddl)
            else:
                creates.append(_replace(b) if b.type in ("FUNCTION", "PROCEDURE") else b.ddl)
    return drops, alters, creates


def transform(src: list[Block], dst: list[Block], gtype: str, key: str) -> str | None:
    """`plan` num SQL só. None se não sabemos gerar."""
    try:
        drops, alters, creates = plan(src, dst, gtype, key)
    except (Unsupported, ValueError, IndexError):
        return None
    return "\n\n".join(drops + alters + creates) or None


def ignored(key: str, patterns: list[str]) -> bool:
    k = key.split(":", 1)[-1]
    return any(fnmatch.fnmatchcase(k, p) for p in patterns)


def _kind(g: Group, pa: list[Block], pb: list[Block]) -> str:
    if g.type == "TABLE":
        ta, tb = any(x.type == "TABLE" for x in pa), any(x.type == "TABLE" for x in pb)
        if ta != tb:
            return "extra" if ta else "missing"
        return "changed"
    if pa and pb:
        return "changed"
    return "extra" if pa else "missing"


def _table_block(g: Group | None) -> Block | None:
    return next((x for x in g.blocks if x.type == "TABLE"), None) if g else None


def renames(gp: dict[str, Group], ge: dict[str, Group]) -> dict[str, dict[str, str]]:
    """Colunas renomeadas no banco, por tabela: {"schema.tabela": {nome no esperado: nome no banco}}."""
    out = {}
    for key in set(gp) & set(ge):
        tp, te = _table_block(gp[key]), _table_block(ge[key])
        if tp and te:
            pairs = rename_pairs(_columns(te.ddl), _columns(tp.ddl))
            if pairs:
                out[key] = pairs
    return out


def _sub_names(text: str, pairs: dict[str, str]) -> str:
    for old, new in pairs.items():
        text = re.sub(rf'(?<![\w$."]){re.escape(old)}(?![\w$"])', new, text)
    return text


def _rewrite(b: Block, owner: str | None, ren: dict[str, dict[str, str]]) -> Block:
    """O bloco do esperado como ficaria depois das renomeações: o que o Postgres atualiza sozinho num RENAME COLUMN.

    - blocos da própria tabela (PK, UNIQUE, índices, CHECK, defaults, triggers, comentários de coluna): o nome da
      coluna onde ele aparece. O CREATE TABLE fica como está: é nele que a renomeação aparece;
    - blocos de outras tabelas: as colunas dentro de `REFERENCES <tabela>(...)`.
    """
    ddl, name = b.ddl, b.name
    if owner in ren and b.type != "TABLE":
        ddl = _sub_names(ddl, ren[owner])
        if b.type in ("DEFAULT", "COMMENT"):
            name = _sub_names(name, ren[owner])
    for table, pairs in ren.items():
        if table == owner:
            continue
        sch, tbl = _split_table(table)
        pat = re.compile(rf"(REFERENCES {re.escape(q(sch))}\.{re.escape(q(tbl))}\()([^)]*)(\))")
        ddl = pat.sub(lambda m: m.group(1) + _sub_names(m.group(2), pairs) + m.group(3), ddl)
    if ddl == b.ddl and name == b.name:
        return b
    return Block(b.type, b.schema, name, ddl, b.pos)


def _equal(pa: list[Block], pb: list[Block]) -> bool:
    da, db = {x.id: x for x in pa}, {x.id: x for x in pb}
    return da.keys() == db.keys() and all(_same(da[k], db[k]) for k in da)


_REFERENCES = re.compile(r"REFERENCES (?P<t>[\w$\"]+\.[\w$\"]+)\(")
_TRIGGER_FN = re.compile(r"EXECUTE (?:FUNCTION|PROCEDURE) (?P<f>[\w$\"]+\.[\w$\"]+)\(")
_VIEWS = ("VIEW", "MATERIALIZED VIEW")


def _diff_ids(pa: list[Block], pb: list[Block]) -> set[tuple[str, str]]:
    da, db = {x.id: x for x in pa}, {x.id: x for x in pb}
    return {k for k in da.keys() | db.keys() if k not in da or k not in db or not _same(da[k], db[k])}


def _block_owner(b: Block, me: str, gone: set[str]) -> str | None:
    """O objeto que sumiu ou apareceu (`gone`) de que este bloco depende: a FK para uma tabela apagada, o trigger
    de uma função apagada. A mudança do bloco é efeito daquela."""
    if b.type == "FK CONSTRAINT":
        m = _REFERENCES.search(b.ddl)
        t = m.group("t").replace('"', "") if m else None
        return t if t in gone and t != me else None
    if b.type == "TRIGGER":
        m = _TRIGGER_FN.search(b.ddl)
        f = f"{m.group('f').replace(chr(34), '')}()" if m else None
        return f if f in gone else None
    return None


def _view_owner(key: str, g: Group, differing: set[str], deps: dict[str, set[str]] | None) -> str | None:
    """A view que sumiu (ou apareceu) junto com algo de que ela depende: pelo catálogo (pg_depend) ou, sem ele,
    pelo nome no texto da view."""
    if deps is not None:
        cands = sorted(d for d in deps.get(key, ()) if d in differing and d != key)
    else:
        text = "\n".join(b.ddl for b in g.blocks)
        cands = sorted(k for k in differing if k != key and re.search(rf"(?<![\w.]){re.escape(k)}(?![\w])", text))
    return cands[0] if cands else None


def table_renames(gp: dict[str, Group], ge: dict[str, Group]) -> dict[str, str]:
    """Tabelas renomeadas no banco: a que só existe no banco e a que só existe no esperado, no mesmo schema, com o
    mesmo CREATE TABLE tirando o nome. Só o par único conta. {schema.nome no banco: schema.nome no esperado}."""
    def body(g: Group, key: str) -> str | None:
        t = _table_block(g)
        if t is None:
            return None
        sch, tbl = _split_table(key)
        return canonical(equivalent_form(t.ddl.replace(f"CREATE TABLE {q(sch)}.{q(tbl)} ", "CREATE TABLE _ ", 1)))

    only_p = {k: body(g, k) for k, g in gp.items() if k not in ge and g.type == "TABLE"}
    only_e = {k: body(g, k) for k, g in ge.items() if k not in gp and g.type == "TABLE"}
    out = {}
    for kp, bp in only_p.items():
        if bp is None:
            continue
        cands = [ke for ke, be in only_e.items() if be == bp and _split_table(ke)[0] == _split_table(kp)[0]]
        twins = [k for k, b in only_p.items() if b == bp]
        if len(cands) == 1 and len(twins) == 1:
            out[kp] = cands[0]
    return out


def _undo_table_renames(photo: str, pairs: dict[str, str]) -> str:
    """O dump do banco como se as tabelas tivessem o nome do esperado: referências qualificadas (FK, view, trigger,
    sequence) e o nome nos cabeçalhos do pg_dump. Os nomes de constraints e índices não mudam num RENAME."""
    for old, new in pairs.items():
        so, to = _split_table(old)
        sn, tn = _split_table(new)
        qualified = re.compile(rf'(?<![\w$."]){re.escape(q(so))}\.{re.escape(q(to))}(?![\w$"])')
        photo = qualified.sub(f"{q(sn)}.{q(tn)}", photo)
        header = re.compile(rf"^(-- Name: ){re.escape(to)}((?: [^;]+)?; Type: [A-Z ]+?; Schema: {re.escape(so)};)", re.M)
        photo = header.sub(lambda m: m.group(1) + tn + m.group(2), photo)
    return photo


def compare(photo: str, expected: str, ignore: list[str] | None = None,
            deps: dict[str, set[str]] | None = None) -> list[Item]:
    """As diferenças entre o banco e o esperado. Tabela renomeada vira um item próprio (`renamed`, um RENAME), e o
    resto é comparado como se ela já tivesse o nome do esperado."""
    tren = table_renames(group(parse(photo)), group(parse(expected)))
    if not tren:
        return _compare(photo, expected, ignore, deps)
    head = []
    for old, new in sorted(tren.items()):
        so, to = _split_table(old)
        sn, tn = _split_table(new)
        head.append(Item(object_key=new, object_type="TABLE", kind="renamed", photo_ddl=None, expected_ddl=None,
                         accept_sql=f"ALTER TABLE {q(sn)}.{q(tn)} RENAME TO {q(to)};",
                         revert_sql=f"ALTER TABLE {q(so)}.{q(to)} RENAME TO {q(tn)};",
                         renamed=[f"{new} → {old}"], members=[new]))
    return head + _compare(_undo_table_renames(photo, tren), expected, ignore, deps)


def _compare(photo: str, expected: str, ignore: list[str] | None = None,
             deps: dict[str, set[str]] | None = None) -> list[Item]:
    """As diferenças entre o banco e o esperado, em conjuntos de mudanças: a raiz e o efeito cascata dela.

    - Coluna renomeada: o Postgres atualiza sozinho o que depende dela (PK, índices, FKs de outras tabelas). O
      esperado é reescrito com o nome novo antes de comparar, então isso nem vira diferença; fica em `cascade`.
    - Diferença que depende de outra diferença vira parte do conjunto dela: FK para uma tabela que sumiu ou mudou,
      trigger de uma função que sumiu, view de uma tabela que mudou (pelo catálogo, `deps`: grupo → grupos de que
      depende, lido do pg_depend dos dois bancos; sem ele, pelo texto). Um `DROP TABLE ... CASCADE` vira um item só.
    - O SQL do conjunto segue as dependências: sai a cascata, sai/muda a raiz, entra a raiz, entra a cascata.
    Uma tabela com mudança própria e também uma FK afetada fica com dois papéis: a FK no conjunto da raiz, o resto
    no item dela.
    """
    gp, ge = group(parse(photo)), group(parse(expected))
    ren = renames(gp, ge)
    ge2 = {k: Group(g.key, g.type, [_rewrite(x, k if g.type == "TABLE" else None, ren) for x in g.blocks])
           for k, g in ge.items()} if ren else ge
    rename_cascade: dict[str, list[str]] = {t: [] for t in ren}
    differing: dict[str, tuple[list[Block], list[Block], list[Block], Group]] = {}
    for key in sorted(set(gp) | set(ge)):
        if ignored(key, ignore or []):
            continue
        a, b, b2 = gp.get(key), ge.get(key), ge2.get(key)
        pa, pb, pb2 = (a.blocks if a else []), (b.blocks if b else []), (b2.blocks if b2 else [])
        if _equal(pa, pb):
            continue
        if key not in ren and pb2 != pb:
            text = "\n".join(x.ddl for x in pb)
            for table in ren:
                sch, tbl = _split_table(table)
                if f"REFERENCES {q(sch)}.{q(tbl)}(" in text:
                    rename_cascade[table].append(f"{(a or b).type.lower()} {key}")
        if _equal(pa, pb2) and key not in ren:
            continue
        differing[key] = (pa, pb, pb2, a if a and (not b or a.type == "TABLE") else b)
    keys = set(differing)
    kinds = {k: _kind(v[3], v[0], v[1]) for k, v in differing.items()}
    gone = {k for k, kd in kinds.items() if kd in ("extra", "missing")}   # existe de um lado só

    # Quem é efeito de quem. Só o que aparece ou some junto com outro objeto: a view que caiu com a tabela, a FK
    # (ou o trigger) de uma tabela que existe dos dois lados para uma tabela (função) que sumiu ou apareceu.
    # Mudança em objeto que existe dos dois lados é dele mesmo (fica no próprio item).
    whole: dict[str, str] = {}
    loose: dict[str, dict[tuple[str, str], str]] = {}
    for key, (pa, _, pb2, g) in differing.items():
        if g.type in _VIEWS:
            owner = _view_owner(key, Group(key, g.type, pa + pb2), keys, deps) if key in gone else None
            if owner:
                whole[key] = owner
            continue
        if key in gone:
            continue
        both = {x.id: x for x in pb2} | {x.id: x for x in pa}
        for bid in _diff_ids(pa, pb2):
            owner = _block_owner(both[bid], key, gone)
            if owner:
                loose.setdefault(key, {})[bid] = owner

    def root(k: str) -> str:
        seen = set()
        while k in whole and k not in seen:
            seen.add(k)
            k = whole[k]
        return k

    # Conjuntos: raiz → [(grupo, ids dos blocos)]
    sets: dict[str, list[tuple[str, set | None]]] = {}
    for key, (pa, _, pb2, g) in differing.items():
        if key in whole:
            sets.setdefault(root(key), []).append((key, None))      # a view toda
            continue
        mine = _diff_ids(pa, pb2) - set(loose.get(key, {}))
        if mine:
            sets.setdefault(key, []).insert(0, (key, mine))
        for bid, owner in loose.get(key, {}).items():
            sets.setdefault(root(owner), []).append((key, {bid}))

    items = []
    for r in sorted(sets):
        if r not in differing:
            continue
        # cascata na ordem de dependência: tabelas (FKs, triggers) antes das views que podem usá-las
        parts = sorted(sets[r], key=lambda p_: (p_[0] != r, differing[p_[0]][3].type in _VIEWS, p_[0]))
        if parts[0][0] != r:              # a raiz não tem mudança própria: só recebe cascata (não acontece hoje)
            parts.insert(0, (r, _diff_ids(differing[r][0], differing[r][2])))
        pa, pb, pb2, g = differing[r]
        members = []
        accept, revert = [[], [], []], [[], [], []]
        photo_txt, exp_txt = [], []
        ok = {"accept": True, "revert": True}
        for i, (key, ids) in enumerate(parts):
            ka, kb, kb2, kg = differing[key]
            sel = (lambda bl: bl) if ids is None else (lambda bl, ids=ids: [x for x in bl if x.id in ids])
            if key == r:
                # a raiz leva os blocos dela que não foram para outro conjunto
                away = set(loose.get(r, {}))
                sel = lambda bl, away=away: [x for x in bl if x.id not in away]
            src_p, dst_e2, show_e = sel(ka), sel(kb2), sel(kb)
            for name, acc, (src, dst) in (("accept", accept, (dst_e2, src_p)), ("revert", revert, (src_p, dst_e2))):
                try:
                    d_, a_, c_ = plan(src, dst, kg.type, key)
                except (Unsupported, ValueError, IndexError):
                    ok[name] = False
                    continue
                if key == r:
                    acc[0] += d_; acc[1] += a_; acc[2] = c_ + acc[2]
                else:
                    acc[0] = d_ + acc[0]; acc[1] += a_; acc[2] += c_
            if key != r:
                members.append(key)
                head = f"-- efeito cascata: {kg.type.lower()} {key}"
                if src_p:
                    photo_txt.append(head + "\n" + "\n\n".join(x.ddl for x in src_p))
                if show_e:
                    exp_txt.append(head + "\n" + "\n\n".join(x.ddl for x in show_e))
        root_p = [x for x in pa if x.id not in loose.get(r, {})]
        root_e = [x for x in pb if x.id not in loose.get(r, {})]
        cascade = [f"{differing[m][3].type.lower()} {m}" for m in dict.fromkeys(members)]
        rc = []
        if r in ren:
            rc = [f"{b.type.lower()} {b.name}" for b in ge[r].blocks
                  if b.type != "TABLE" and _rewrite(b, r, ren) is not b] + rename_cascade[r]
        items.append(Item(
            object_key=g.key, object_type=g.type, kind=kinds[r],
            photo_ddl="\n\n".join([x.ddl for x in root_p] + photo_txt) or None,
            expected_ddl="\n\n".join([x.ddl for x in root_e] + exp_txt) or None,
            accept_sql=("\n\n".join(accept[0] + accept[1] + accept[2]) or None) if ok["accept"] else None,
            revert_sql=("\n\n".join(revert[0] + revert[1] + revert[2]) or None) if ok["revert"] else None,
            renamed=[f"{o} → {n}" for o, n in ren.get(r, {}).items()],
            cascade=rc + cascade, members=[r] + list(dict.fromkeys(members))))
    return items


def _atoms(dump: str) -> set[tuple[str, str, str]]:
    """O schema em pedaços independentes: cada linha de um CREATE TABLE (coluna, constraint) e cada outro bloco."""
    out = set()
    for b in parse(dump):
        name = f"{b.schema}.{b.name}"
        lines = canonical(equivalent_form(b.ddl)).splitlines() if b.type == "TABLE" else [equivalent_form(b.ddl)]
        out |= {(b.type, name, line.strip()) for line in lines}
    return out


def already_there(photo: str, before: str, after: str) -> bool:
    """O banco já tem tudo o que uma versão muda (de `before` para `after`)? Outras diferenças do banco não importam.
    Versão que não muda schema (só dados) nunca está "lá": não dá para saber."""
    db, a, b = _atoms(photo), _atoms(before), _atoms(after)
    return a != b and b - a <= db and not (a - b) & db


@dataclass(frozen=True)
class Script:
    sql: str                      # o SQL de todos os itens, na ordem de aplicar
    unsupported: list[str]        # itens sem SQL gerado ("tipo objeto"): o DBA escreve


_PREREQUISITES = {"SCHEMA": 0, "EXTENSION": 1, "TYPE": 2, "DOMAIN": 3}


def script(items: list[Item], direction: str = "revert") -> Script:
    """Junta o SQL dos itens (`revert`: banco → esperado; `accept`: esperado → banco) num script só.

    Ordem: primeiro o que cria schema, extensão, tipo ou domínio (nesta ordem), depois os outros itens na ordem do
    `compare`, por último o que apaga esses, na ordem inversa (um schema só sai vazio; um tipo, sem coluna usando).
    """
    first, middle, last, unsupported = [], [], [], []
    for it in items:
        sql = it.revert_sql if direction == "revert" else it.accept_sql
        if not sql:
            unsupported.append(f"{it.object_type.lower()} {it.object_key}")
            continue
        part = f"-- {it.kind}: {it.object_type.lower()} {it.object_key}\n{sql}"
        rank = _PREREQUISITES.get(it.object_type)
        if rank is not None and it.kind in ("extra", "missing"):
            # revert: o que sobra no banco sai, o que falta entra. accept é o contrário.
            if (it.kind == "missing") == (direction == "revert"):
                first.append((rank, part))
            else:
                last.append((-rank, part))
        elif it.kind == "renamed":            # os outros itens já usam o nome do esperado
            first.append((len(_PREREQUISITES), part))
        else:
            middle.append(part)
    ordered = lambda parts: [p for _, p in sorted(parts, key=lambda x: x[0])]
    return Script("\n\n".join(ordered(first) + middle + ordered(last)), unsupported)
