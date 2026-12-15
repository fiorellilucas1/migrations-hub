"""Regras da casa do linter (Gestão → Linter).

Uma regra é {key, name, target, kind, params, pattern, message, level}. Quase todas são montadas na tela, sem escrever
código: `kind` diz o que conferir e `params`, com o quê.
- `columns` {columns}, `has_pk`, `has_comment`: a tabela criada tem as colunas, a chave primária e o comentário. Vale o
  que a migration inteira faz (uma coluna que entra num ALTER depois conta);
- `format` {prefixes, with_table}: o nome começa com um dos prefixos, leva a tabela e o resto é minúsculo;
- `type_by_name` {suffix, type}: coluna com esse final de nome é desse tipo. `no_types` {types}: tipos proibidos;
- `named`: a restrição tem o nome escrito;
- `blocks` / `no_blocks` {items}: o que a function, a procedure ou o comando precisa ter ou não pode ter (as chaves de
  ITEMS ou um texto solto). `no_star`: view sem `SELECT *`.

As de expressão regular continuam, para o que não cabe acima:
- `name`: o nome inteiro do objeto que a migration cria ou renomeia bate com o padrão (diferencia maiúsculas, como o
  Postgres: sem aspas o nome vira minúsculo). `{tabela}` no padrão vira o nome da tabela do objeto;
- `require`: o comando que cria o objeto tem o trecho (com os comentários: dá para exigir um cabeçalho);
- `forbid`: o comando não tem o trecho (sem olhar os comentários). Com o alvo `any`, qualquer comando.
Nos trechos, maiúsculas não importam e qualquer sequência de espaços e quebras de linha conta como um espaço só.

Só vê o SQL escrito na migration: não o que um `DO` ou um `EXECUTE` monta. Objeto sem nome escrito (restrição ou
índice que o Postgres nomeia sozinho) não é conferido.

O padrão é escrito por uma pessoa e pode ser lento demais (`(a+)+$`), então as regras rodam num processo à parte, com
tempo limite. Por isso este arquivo não importa nada do app: ele mesmo é o programa do processo.
"""
import json
import re
import signal
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Callable

TABLE_TARGETS = ("column", "index", "primary_key", "foreign_key", "unique", "check", "trigger")  # aceitam {tabela}
NAME_ONLY = ("column", "index", "primary_key", "foreign_key", "unique", "check", "schema", "sequence", "type")
TABLE_HOLE = "{tabela}"
RULE_SECONDS = 2.0
TOTAL_SECONDS = 60


class HouseRulesError(Exception):
    """Uma regra da casa não rodou (padrão inválido ou lento demais)."""


# --- leitura do SQL ---------------------------------------------------------------------------------------------

TOKEN = re.compile(r"""
    (?P<comment>--[^\n]*|/\*.*?(?:\*/|\Z))
  | (?P<body>\$(?P<tag>(?:[^\W\d]\w*)?)\$.*?(?:\$(?P=tag)\$|\Z))
  | (?P<text>[eE]'(?:[^'\\]|\\.|'')*(?:'|\Z)|'(?:[^']|'')*(?:'|\Z))
  | (?P<quoted>"(?:[^"]|"")*(?:"|\Z))
  | (?P<word>[^\W\d][\w$]*)
  | (?P<space>\s+)
  | (?P<other>.)
""", re.X | re.S)


@dataclass
class Token:
    kind: str
    text: str

    @property
    def key(self) -> str:
        """A palavra-chave (ou o símbolo); vazio para texto, corpo e nome entre aspas."""
        return self.text.upper() if self.kind in ("word", "other") else ""


@dataclass
class Obj:
    target: str
    name: str
    table: str | None = None
    created: bool = True
    type: str | None = None       # da coluna, já no nome canônico (norm_type)
    retyped: bool = False         # ALTER COLUMN ... TYPE: confere o tipo, não o nome
    opaque: bool = False          # CREATE TABLE AS, LIKE, INHERITS, PARTITION OF: as colunas não estão no comando


@dataclass
class Statement:
    raw: str                                       # com os comentários, espaços juntados
    code: str                                      # sem os comentários
    tokens: list[Token] = field(default_factory=list)


def _strip_comments(text: str) -> str:
    out = []
    for m in TOKEN.finditer(text):
        if m.lastgroup == "comment":
            out.append(" ")
        elif m.group("body"):
            mark = f"${m.group('tag')}$"
            inner = m.group("body")[len(mark):]
            closed = inner.endswith(mark)
            out.append(mark + _strip_comments(inner[:-len(mark)] if closed else inner) + (mark if closed else ""))
        else:
            out.append(m.group())
    return "".join(out)


def _kind(m: re.Match) -> str:
    return next(k for k in ("comment", "body", "text", "quoted", "word", "space", "other") if m.group(k) is not None)


def statements(sql: str) -> list[Statement]:
    """Os comandos do SQL. O `;` de um corpo `BEGIN ATOMIC ... END` não separa."""
    out, tokens, start, atomic = [], [], 0, 0

    def close(end: int) -> None:
        if tokens:
            text = sql[start:end]
            out.append(Statement(" ".join(text.split()), " ".join(_strip_comments(text).split()), list(tokens)))
        tokens.clear()

    for m in TOKEN.finditer(sql):
        kind = _kind(m)
        if kind in ("space", "comment"):
            continue
        tok = Token(kind, m.group())
        if tok.key == "ATOMIC" and tokens and tokens[-1].key == "BEGIN":
            atomic = 1
        elif atomic and tok.key == "CASE":
            atomic += 1
        elif atomic and tok.key == "END":
            atomic -= 1
        if tok.key == ";" and not atomic:
            close(m.start())
            start = m.end()
            continue
        tokens.append(tok)
    close(len(sql))
    return out


class Cursor:
    def __init__(self, tokens: list[Token]):
        self.t, self.i = tokens, 0

    def key(self, ahead: int = 0) -> str:
        return self.t[self.i + ahead].key if self.i + ahead < len(self.t) else ""

    def take(self, *words: str) -> bool:
        if all(self.key(n) == w for n, w in enumerate(words)):
            self.i += len(words)
            return True
        return False

    def ident(self) -> str | None:
        if self.i >= len(self.t) or self.t[self.i].kind not in ("word", "quoted"):
            return None
        tok = self.t[self.i]
        self.i += 1
        return tok.text[1:-1].replace('""', '"') if tok.kind == "quoted" else tok.text.lower()

    def name(self) -> str | None:
        """Nome com ou sem schema: devolve só a última parte."""
        name = self.ident()
        while name is not None and self.key() == "." and self.i + 1 < len(self.t):
            self.i += 1
            name = self.ident()
        return name

    def seek(self, *words: str) -> bool:
        """Vai para depois da próxima ocorrência da sequência, fora de parênteses."""
        depth = 0
        while self.i < len(self.t):
            if depth == 0 and self.take(*words):
                return True
            depth += {"(": 1, ")": -1}.get(self.key(), 0)
            self.i += 1
        return False


CONSTRAINTS = {"PRIMARY": "primary_key", "FOREIGN": "foreign_key", "REFERENCES": "foreign_key", "UNIQUE": "unique",
               "CHECK": "check"}
NOT_COLUMN = {"CONSTRAINT", "PRIMARY", "FOREIGN", "UNIQUE", "CHECK", "EXCLUDE", "LIKE"}
SIMPLE = {"VIEW": "view", "PROCEDURE": "procedure", "SEQUENCE": "sequence", "TYPE": "type", "DOMAIN": "type"}


def _parts(tokens: list[Token]) -> list[list[Token]]:
    """Separa por vírgula, fora de parênteses e colchetes."""
    out, depth = [[]], 0
    for t in tokens:
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(t.key, 0)
        if t.key == "," and depth == 0:
            out.append([])
        else:
            out[-1].append(t)
    return [p for p in out if p]


TYPE_END = {"CONSTRAINT", "NOT", "NULL", "DEFAULT", "PRIMARY", "UNIQUE", "CHECK", "REFERENCES", "GENERATED", "COLLATE",
            "STORAGE", "COMPRESSION", "USING"}
TYPE_ALIAS = {"int": "integer", "int4": "integer", "int8": "bigint", "int2": "smallint", "bool": "boolean",
              "decimal": "numeric", "varchar": "character varying", "bpchar": "character", "char": "character",
              "float8": "double precision", "float4": "real", "float": "double precision", "serial4": "serial",
              "serial8": "bigserial", "serial2": "smallserial", "varbit": "bit varying",
              "timestamptz": "timestamp with time zone", "timestamp without time zone": "timestamp",
              "timetz": "time with time zone", "time without time zone": "time"}


def norm_type(text: str) -> str:
    """varchar(20) e character varying são o mesmo tipo: tira o tamanho, o [] e o schema e usa o nome do Postgres."""
    name = " ".join(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", text.lower().replace('"', "")).split()).split(".")[-1].strip()
    return TYPE_ALIAS.get(name, name)


def _type(c: Cursor) -> str | None:
    """O tipo na posição do cursor, até a próxima cláusula da coluna."""
    words, depth = [], 0
    while c.i < len(c.t) and not (depth == 0 and c.key() in TYPE_END):
        depth += {"(": 1, ")": -1}.get(c.key(), 0)
        words.append(c.t[c.i].text)
        c.i += 1
    return norm_type(" ".join(words).replace(" . ", ".")) or None if words else None


def _element(tokens: list[Token], table: str) -> list[Obj]:
    """Uma coluna ou restrição, de CREATE TABLE ou de ALTER TABLE ... ADD. Restrição sem nome escrito sai como
    `unnamed`, com o tipo dela no nome."""
    out, c = [], Cursor(tokens)
    if c.key() not in NOT_COLUMN:
        column = c.ident()
        if column is None:
            return []
        out.append(Obj("column", column, table, type=_type(c)))
    depth, whole = 0, False
    while c.i < len(tokens):
        if depth == 0 and c.take("CONSTRAINT"):
            name = c.ident()
            if name and c.key() in CONSTRAINTS:
                out.append(Obj(CONSTRAINTS[c.key()], name, table))
                whole = whole or c.key() == "FOREIGN"
                c.i += 1
            continue
        if depth == 0 and c.key() in CONSTRAINTS and not (whole and c.key() == "REFERENCES"):
            whole = whole or c.key() == "FOREIGN"
            out.append(Obj("unnamed", CONSTRAINTS[c.key()], table))
        depth += {"(": 1, ")": -1}.get(c.key(), 0)
        c.i += 1
    return out


def _create(c: Cursor) -> list[Obj]:
    c.take("OR", "REPLACE")
    while c.key() in ("GLOBAL", "LOCAL", "TEMP", "TEMPORARY", "UNLOGGED", "RECURSIVE", "UNIQUE", "MATERIALIZED",
                      "CONSTRAINT", "FOREIGN"):
        c.i += 1
    what = c.key()
    c.i += 1
    if what == "INDEX":
        c.take("CONCURRENTLY")
    c.take("IF", "NOT", "EXISTS")
    if what == "SCHEMA":
        name = None if c.key() == "AUTHORIZATION" else c.ident()
        return [Obj("schema", name)] if name else []
    if what == "INDEX":
        name = None if c.key() == "ON" else c.name()
        if not name or not c.take("ON"):
            return []
        c.take("ONLY")
        return [Obj("index", name, c.name())]
    if what not in ("TABLE", "FUNCTION", "TRIGGER", *SIMPLE):
        return []
    name = c.name()
    if not name:
        return []
    if what == "FUNCTION":
        trigger = c.seek("RETURNS") and c.name() == "trigger"
        return [Obj("trigger_function" if trigger else "function", name)]
    if what == "TRIGGER":
        return [Obj("trigger", name, c.name() if c.seek("ON") else None)]
    if what != "TABLE":
        return [Obj(SIMPLE[what], name)]
    created = Obj("table", name)
    out = [created]
    if c.take("PARTITION", "OF"):
        created.opaque = True
        c.name()
    if c.key() == "(":
        depth, inner = 0, []
        for t in c.t[c.i:]:
            depth += {"(": 1, ")": -1}.get(t.key, 0)
            if depth == 0:
                break
            inner.append(t)
        parts = _parts(inner[1:])
        rest = {t.key for t in c.t[c.i + len(inner):]}
        created.opaque = created.opaque or bool(rest & {"INHERITS", "AS"}) or any(p[0].key == "LIKE" for p in parts)
        for part in parts:
            out += _element(part, name)
    else:
        created.opaque = True
    return out


def _alter(c: Cursor) -> list[Obj]:
    c.take("MATERIALIZED")
    c.take("FOREIGN")
    what = c.key()
    c.i += 1
    c.take("IF", "EXISTS")
    if what == "TABLE":
        c.take("ONLY")
        table = c.name()
        c.take("*")
        out = []
        for part in _parts(c.t[c.i:]) if table else []:
            p = Cursor(part)
            if p.take("ADD"):
                p.take("COLUMN")
                p.take("IF", "NOT", "EXISTS")
                out += _element(part[p.i:], table)
            elif p.take("RENAME"):
                if p.take("TO"):
                    out.append(Obj("table", p.ident() or "", created=False))
                elif p.key() != "CONSTRAINT":     # o tipo da restrição renomeada não está no comando
                    p.take("COLUMN")
                    p.ident()
                    if p.take("TO"):
                        out.append(Obj("column", p.ident() or "", table, created=False))
            elif p.take("ALTER"):
                p.take("COLUMN")
                column = p.ident()
                if p.take("SET", "DATA", "TYPE") or p.take("TYPE"):
                    out.append(Obj("column", column or "", table, created=False, type=_type(p), retyped=True))
        return out
    target = {"INDEX": "index", "FUNCTION": "function", "TRIGGER": "trigger", "SCHEMA": "schema", **SIMPLE}.get(what)
    if not target:
        return []
    table = None
    if what == "TRIGGER":
        c.ident()
        table = c.name() if c.take("ON") else None
    name = c.ident() if c.seek("RENAME", "TO") else None
    return [Obj(target, name, table, created=False)] if name else []


def objects(stmt: Statement) -> list[Obj]:
    c = Cursor(stmt.tokens)
    found = _create(c) if c.take("CREATE") else _alter(c) if c.take("ALTER") else []
    return [o for o in found if o.name]


# --- as regras --------------------------------------------------------------------------------------------------

LABEL = {"table": "tabela", "column": "coluna", "index": "índice", "primary_key": "chave primária",
         "foreign_key": "chave estrangeira", "unique": "restrição única", "check": "check", "view": "view",
         "function": "function", "trigger_function": "function de trigger", "procedure": "procedure",
         "trigger": "trigger", "schema": "schema", "sequence": "sequence", "type": "tipo"}

# O que cada objeto aceita conferir sem expressão regular, na ordem da tela.
ROUTINES = ("function", "trigger_function", "procedure")
KINDS: dict[str, tuple[str, ...]] = {
    "table": ("columns", "has_pk", "has_comment", "format"), "column": ("type_by_name", "no_types", "format"),
    "constraint": ("named",), **{t: ("format",) for t in ("primary_key", "foreign_key", "unique", "check", "index",
                                                          "trigger", "sequence", "schema", "type")},
    "view": ("no_star", "format"), **{t: ("blocks", "no_blocks", "format") for t in ROUTINES}, "any": ("no_blocks",)}
GUIDED = {k for kinds in KINDS.values() for k in kinds}
# Onde o nome do objeto costuma levar o da tabela.
WITH_TABLE = ("index", "primary_key", "foreign_key", "unique", "check", "trigger")

# Os itens prontos de `blocks` e `no_blocks`: expressão no comando (sem comentários) ou função que lê o comando.
ITEMS: dict[str, Callable[[Statement], bool]] = {
    "search_path": lambda s: bool(re.search(r"\bSET search_path\b", s.code, re.I)),
    "exception": lambda s: bool(re.search(r"\bEXCEPTION WHEN\b", s.code, re.I)),
    "header_comment": lambda s: s.raw.startswith(("--", "/*")),
    "security_definer": lambda s: bool(re.search(r"\bSECURITY DEFINER\b", s.code, re.I)),
    "dynamic_sql": lambda s: bool(re.search(r"\bEXECUTE\b(?! (?:FUNCTION|PROCEDURE)\b)", s.code, re.I)),
    "commit": lambda s: bool(re.search(r"\b(?:COMMIT|ROLLBACK)\b", s.code, re.I)),
    "grant_public": lambda s: bool(re.search(r"^GRANT .* TO (?:.*, ?)?PUBLIC\b", s.code, re.I)),
    "update_without_where": lambda s: _without_where(s, "UPDATE"),
    "delete_without_where": lambda s: _without_where(s, "DELETE"),
    "truncate": lambda s: bool(re.search(r"^TRUNCATE\b", s.code, re.I)),
    "disable_trigger": lambda s: bool(re.search(r"^ALTER TABLE .* DISABLE TRIGGER\b", s.code, re.I)),
}
ITEM_LABEL = {"search_path": "search_path fixo", "exception": "bloco EXCEPTION", "header_comment": "comentário no topo",
              "security_definer": "SECURITY DEFINER", "dynamic_sql": "EXECUTE de texto montado",
              "commit": "COMMIT", "grant_public": "GRANT para PUBLIC", "truncate": "TRUNCATE",
              "update_without_where": "UPDATE sem WHERE", "delete_without_where": "DELETE sem WHERE",
              "disable_trigger": "DISABLE TRIGGER"}
BLOCK_ITEMS = ("search_path", "exception", "header_comment")
NO_BLOCK_ITEMS = ("security_definer", "dynamic_sql", "commit")
ANY_ITEMS = ("grant_public", "update_without_where", "delete_without_where", "truncate", "disable_trigger")


def _without_where(stmt: Statement, verb: str) -> bool:
    """UPDATE ou DELETE (direto ou depois de um WITH) sem WHERE próprio: o de uma subconsulta não conta."""
    depth, top = 0, []
    for t in stmt.tokens:
        depth += {"(": 1, ")": -1}.get(t.key, 0)
        if depth == 0:
            top.append(t.key)
    if not top or top[0] not in (verb, "WITH"):
        return False
    main = next((k for k in top if k in ("SELECT", "INSERT", "UPDATE", "DELETE", "MERGE")), None)
    return main == verb and "WHERE" not in top


def has_item(stmt: Statement, item: str) -> bool:
    if item in ITEMS:
        return ITEMS[item](stmt)
    return " ".join(item.lower().split()) in stmt.code.lower()


def has_star(stmt: Statement) -> bool:
    """`SELECT *` ou `t.*`; o `count(*)` e a multiplicação não contam."""
    body, before = [], ""
    for t in stmt.tokens:
        if t.key == "*" and (before in ("SELECT", "DISTINCT", "ALL", ".") or (before == "," and "FROM" not in body)):
            return True
        before = t.key or t.kind
        body.append(before)
    return False


def format_pattern(target: str, params: dict) -> str:
    """O `format` como expressão: é a mesma conferência das regras de nome escritas à mão."""
    prefixes = [re.escape(p) for p in params.get("prefixes") or []]
    start = (prefixes[0] + "_" if len(prefixes) == 1 else f"({'|'.join(prefixes)})_") if prefixes else ""
    if target == "primary_key":     # <tabela>_pkey é o nome que o Liquibase dá nas tabelas do modo guiado
        return f"{start}{TABLE_HOLE}|{TABLE_HOLE}_pkey" if params.get("with_table") else f"{start}[a-z0-9_]+"
    if params.get("with_table"):
        return f"{start}{TABLE_HOLE}_[a-z0-9_]+"
    return f"{start}[a-z0-9_]+" if start else "[a-z][a-z0-9_]*"


def format_hint(target: str, params: dict, table: str | None = None) -> str:
    """Como o nome deveria ser, sem expressão: "comece com ix_member_"."""
    prefixes = params.get("prefixes") or []
    tail = f"{table or 'tabela'}" if params.get("with_table") else ""
    starts = [f"{p}_{tail}" for p in prefixes] or ([tail] if tail else [])
    if not starts:
        return "use minúsculas, números e _, começando por letra"
    if target == "primary_key" and tail:
        return "use " + " ou ".join(starts)
    return "comece com " + " ou ".join(s if s.endswith("_") else s + "_" for s in starts) + ", em minúsculas"


def _list(params: dict, key: str, limit: int = 100) -> list[str] | None:
    xs = params.get(key)
    if not isinstance(xs, list) or not all(isinstance(x, str) and 0 < len(x.strip()) <= limit for x in xs):
        return None
    return xs if len(xs) <= 30 and len({x.strip().lower() for x in xs}) == len(xs) else None


def guided_problem(target: str, kind: str, params: dict) -> str | None:
    """Por que a regra montada na tela não é aceita, ou None."""
    if kind not in KINDS.get(target, ()):
        return "Esse objeto não aceita essa conferência."
    expected = {"columns": {"columns"}, "format": {"prefixes", "with_table"}, "type_by_name": {"suffix", "type"},
                "no_types": {"types"}, "blocks": {"items"}, "no_blocks": {"items"}}.get(kind, set())
    if set(params) - expected:
        return "Há campos que essa conferência não usa."
    if kind == "columns":
        cols = _list(params, "columns", 63)
        if not cols or not all(re.fullmatch(r"[a-z_][a-z0-9_]*", c) for c in cols):
            return "Escolha ao menos uma coluna, em minúsculas."
    elif kind == "no_types" and not _list(params, "types", 63):
        return "Escolha ao menos um tipo."
    elif kind in ("blocks", "no_blocks") and not _list(params, "items"):
        return "Escolha ao menos um item."
    elif kind == "type_by_name":
        suffix, type_ = params.get("suffix"), params.get("type")
        if not isinstance(suffix, str) or not re.fullmatch(r"[a-z0-9_]{1,40}", suffix):
            return "Diga com o que o nome termina, em minúsculas."
        if not isinstance(type_, str) or not type_.strip() or len(type_) > 63:
            return "Diga qual é o tipo."
    elif kind == "format":
        prefixes = _list({"p": params.get("prefixes", [])}, "p", 20)
        if prefixes is None or not all(re.fullmatch(r"[a-z][a-z0-9]*", p) for p in prefixes):
            return "O começo do nome é só letras minúsculas e números, sem _."
        if not isinstance(params.get("with_table", False), bool) or (params.get("with_table") and target not in WITH_TABLE):
            return "O nome da tabela só entra em índice, constraint e trigger."
    return None


def _facts(parsed: list[tuple[Statement, list[Obj]]]) -> dict[str, dict]:
    """Por tabela, o que a migration inteira faz: as colunas, se tem chave primária e se tem comentário."""
    facts: dict[str, dict] = {}
    for stmt, objs in parsed:
        for o in objs:
            f = facts.setdefault(o.name if o.target == "table" else o.table or "", {"columns": set(), "pk": False, "comment": False})
            if o.target == "column" and not o.retyped:
                f["columns"].add(o.name)
            if o.target in ("primary_key", "made_pk") or (o.target == "unnamed" and o.name == "primary_key"):
                f["pk"] = True
        c = Cursor(stmt.tokens)
        if c.take("COMMENT", "ON", "TABLE"):
            table = c.name()
            if table and c.take("IS") and c.key() != "NULL":
                facts.setdefault(table, {"columns": set(), "pk": False, "comment": False})["comment"] = True
    return facts


def _join(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else f"{', '.join(xs[:-1])} e {xs[-1]}"


def _reason(rule: dict, o: Obj | None, stmt: Statement, facts: dict[str, dict]) -> str | None | bool:
    """O motivo, None se está certo, ou False se a regra não vale para este objeto."""
    kind, p = rule["kind"], rule["params"] or {}
    if kind in ("columns", "has_pk", "has_comment"):
        if not o.created or (o.opaque and kind != "has_comment"):
            return False
        f = facts[o.name]
        if kind == "columns":
            missing = [c for c in p["columns"] if c not in f["columns"]]
            return (f"falta a coluna {missing[0]}" if len(missing) == 1 else f"faltam as colunas {_join(missing)}") if missing else None
        if kind == "has_pk":
            return None if f["pk"] else "não tem chave primária"
        return None if f["comment"] else "falta o COMMENT ON TABLE"
    if kind == "type_by_name":
        if not o.type or not o.name.endswith(p["suffix"]):
            return False
        return None if o.type == norm_type(p["type"]) else f"deveria ser {p['type']}, é {o.type}"
    if kind == "no_types":
        if not o.type:
            return False
        banned = next((t for t in p["types"] if norm_type(t) == o.type), None)
        return f"o tipo {banned} não é usado aqui" if banned else None
    if kind == "no_star":
        return "use a lista de colunas no lugar do *" if o.created and has_star(stmt) else None if o.created else False
    if o is not None and not o.created:
        return False
    found = [i for i in p["items"] if has_item(stmt, i) == (kind == "no_blocks")]
    if not found:
        return None
    return ("não pode ter " if kind == "no_blocks" else "falta ") + _join([ITEM_LABEL.get(i, i) for i in found])


def apply_guided(rule: dict, parsed: list[tuple[Statement, list[Obj]]], facts: dict[str, dict]) -> tuple[int, list[dict]]:
    """Como apply_rule, para as regras montadas na tela: a mensagem diz o que falta."""
    target, out, checked = rule["target"], [], 0

    def found(index: int, stmt: Statement, what: str, why: str) -> None:
        extra = f". {rule['message']}" if rule["message"] else ""
        out.append({"rule": rule["key"], "level": rule["level"], "message": f"{what}: {why}{extra}",
                    "statement": _short(stmt.code), "index": index})

    for index, (stmt, objs) in enumerate(parsed):
        if target == "any":
            checked += 1
            why = _reason(rule, None, stmt, facts)
            if why:
                found(index, stmt, "Comando", why)
            continue
        for o in objs:
            if rule["kind"] == "named":
                if o.target in CONSTRAINTS.values() or o.target == "unnamed":
                    checked += 1
                    if o.target == "unnamed":
                        found(index, stmt, f"{LABEL[o.name].capitalize()} em {o.table}", "escreva o nome com CONSTRAINT")
                continue
            if o.target != target:
                continue
            if rule["kind"] == "format":
                if o.retyped or (rule["params"].get("with_table") and not o.table):
                    continue
                pattern = format_pattern(target, rule["params"]).replace(TABLE_HOLE, re.escape(o.table or ""))
                why = None if re.fullmatch(pattern, o.name) else format_hint(target, rule["params"], o.table)
            else:
                why = _reason(rule, o, stmt, facts)
            if why is False:
                continue
            checked += 1
            if why:
                found(index, stmt, f"{LABEL[target].capitalize()} {o.name}", why)
    return checked, out


def problem(target: str, kind: str, pattern: str) -> str | None:
    """Por que a regra não é aceita, ou None."""
    if target == "any" and kind != "forbid":
        return "Qualquer comando só aceita “Não pode ter”."
    if target in NAME_ONLY and kind != "name":
        return "Esse objeto só aceita regra de nome."
    if TABLE_HOLE in pattern and (kind != "name" or target not in TABLE_TARGETS):
        return "{tabela} só vale no nome de coluna, índice, constraint e trigger."
    try:
        re.compile(pattern.replace(TABLE_HOLE, "x"))
    except (re.error, RecursionError, OverflowError) as e:
        return f"Expressão regular inválida: {e}"
    return None


def _short(text: str) -> str:
    return text if len(text) <= 300 else text[:297] + "..."


def apply_rule(rule: dict, parsed: list[tuple[Statement, list[Obj]]]) -> tuple[int, list[dict]]:
    """Quantos objetos (ou comandos, no alvo `any`) a regra conferiu e o que ela acusou. `index`: a posição do
    comando (ou da operação guiada)."""
    target, kind, pattern = rule["target"], rule["kind"], rule["pattern"]
    out, checked = [], 0

    def found(index: int, stmt: Statement, what: str) -> None:
        detail = f": {rule['message']}" if rule["message"] else ""
        out.append({"rule": rule["key"], "level": rule["level"], "message": f"{rule['name']} ({what}){detail}",
                    "statement": _short(stmt.code), "index": index})

    for index, (stmt, objs) in enumerate(parsed):
        if target == "any":
            checked += 1
            if re.search(pattern, stmt.code, re.I):
                found(index, stmt, "qualquer comando")
            continue
        for o in objs:
            if o.target != target:
                continue
            if kind == "name":
                if o.retyped:
                    continue
                if TABLE_HOLE in pattern and not o.table:   # ALTER INDEX ... RENAME não diz a tabela
                    continue
                bad = not re.fullmatch(pattern.replace(TABLE_HOLE, re.escape(o.table or "")), o.name)
            elif not o.created:
                continue
            elif kind == "require":
                bad = not re.search(pattern, stmt.raw, re.I)
            else:
                bad = bool(re.search(pattern, stmt.code, re.I))
            checked += 1
            if bad:
                found(index, stmt, f"{LABEL[target]} {o.name}")
    return checked, out


def needs_sql(rule: dict) -> bool:
    """A regra lê o texto do comando, que no modo guiado ainda não existe: fica para o check."""
    return rule["kind"] in ("require", "forbid", "blocks", "no_blocks", "no_star")


def run(sql: str, rules: list[dict]) -> list[dict]:
    """Os achados das regras ligadas, na ordem das regras. Levanta HouseRulesError se uma não rodar."""
    return [{k: v for k, v in f.items() if k != "index"} for f in inspect(rules, sql=sql)["findings"]]


def inspect(rules: list[dict], *, sql: str | None = None, objects: list[list[dict]] | None = None) -> dict:
    """{checked: {regra: quantos objetos conferiu}, findings}. Confere um SQL ou, sem SQL (modo guiado), os objetos de
    cada operação (os campos de Obj); aí só valem as regras que não leem o texto do comando (ver `needs_sql`)."""
    rules = [r for r in rules if r["level"] != "off" and (objects is None or not needs_sql(r))]
    if not rules:
        return {"checked": {}, "findings": []}
    try:
        r = subprocess.run([sys.executable, "-I", __file__], input=json.dumps({"sql": sql, "objects": objects, "rules": rules}),
                           capture_output=True, text=True, timeout=TOTAL_SECONDS)
        answer = json.loads(r.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        raise HouseRulesError(f"as regras da casa não rodaram: {e}") from e
    if answer.get("error"):
        raise HouseRulesError(answer["error"])
    return answer


class _Slow(Exception):
    pass


def _alarm(*_):
    raise _Slow


def main() -> None:
    job = json.load(sys.stdin)
    signal.signal(signal.SIGALRM, _alarm)
    if job["objects"] is None:
        parsed = [(s, objects(s)) for s in statements(job["sql"])]
    else:
        parsed = [(Statement("", ""), [Obj(**o) for o in objs]) for objs in job["objects"]]
    facts = _facts(parsed)
    checked, findings = {}, []
    for rule in job["rules"]:
        try:
            signal.setitimer(signal.ITIMER_REAL, RULE_SECONDS)
            checked[rule["key"]], found = (apply_guided(rule, parsed, facts) if rule["kind"] in GUIDED
                                           else apply_rule(rule, parsed))
            signal.setitimer(signal.ITIMER_REAL, 0)
            findings += found
        except _Slow:
            json.dump({"error": f"a regra da casa “{rule['name']}” demorou mais de {RULE_SECONDS:g} s. "
                                "Simplifique o padrão em Gestão → Linter."}, sys.stdout)
            return
        except re.error as e:
            json.dump({"error": f"a regra da casa “{rule['name']}” tem um padrão inválido: {e}"}, sys.stdout)
            return
    json.dump({"checked": checked, "findings": findings}, sys.stdout)


if __name__ == "__main__":
    main()
