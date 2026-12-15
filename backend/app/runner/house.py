"""Regras da casa do linter (Gestão → Linter): nome de objeto, trecho obrigatório e trecho proibido.

Uma regra é {key, name, target, kind, pattern, message, level}:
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


def _element(tokens: list[Token], table: str) -> list[Obj]:
    """Uma coluna ou restrição, de CREATE TABLE ou de ALTER TABLE ... ADD."""
    out, c = [], Cursor(tokens)
    if c.key() not in NOT_COLUMN:
        column = c.ident()
        if column is None:
            return []
        out.append(Obj("column", column, table))
    depth = 0
    while c.i < len(tokens):
        if depth == 0 and c.take("CONSTRAINT"):
            name = c.ident()
            if name and c.key() in CONSTRAINTS:
                out.append(Obj(CONSTRAINTS[c.key()], name, table))
            continue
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
    out = [Obj("table", name)]
    if c.take("PARTITION", "OF"):
        c.name()
    if c.key() == "(":
        depth, inner = 0, []
        for t in c.t[c.i:]:
            depth += {"(": 1, ")": -1}.get(t.key, 0)
            if depth == 0:
                break
            inner.append(t)
        for part in _parts(inner[1:]):
            out += _element(part, name)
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
         "trigger": "trigger", "schema": "schema", "sequence": "sequence", "type": "type"}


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


def run(sql: str, rules: list[dict]) -> list[dict]:
    """Os achados das regras ligadas, na ordem das regras. Levanta HouseRulesError se uma não rodar."""
    return [{k: v for k, v in f.items() if k != "index"} for f in inspect(rules, sql=sql)["findings"]]


def inspect(rules: list[dict], *, sql: str | None = None, objects: list[list[dict]] | None = None) -> dict:
    """{checked: {regra: quantos objetos conferiu}, findings}. Confere um SQL ou, sem SQL (modo guiado), os objetos de
    cada operação (os campos de Obj); aí só as regras de nome valem."""
    rules = [r for r in rules if r["level"] != "off" and (objects is None or r["kind"] == "name")]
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
    checked, findings = {}, []
    for rule in job["rules"]:
        try:
            signal.setitimer(signal.ITIMER_REAL, RULE_SECONDS)
            checked[rule["key"]], found = apply_rule(rule, parsed)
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
