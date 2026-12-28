"""Configuração do linter (Gestão → Linter): o catálogo das regras prontas e o que o gestor mudou.

- Regras prontas: as do Squawk (a versão fixa em `liquibase.Dockerfile`) e a `irreversible`, com o nível de fábrica. O
  banco (`lint.lint_levels`) só guarda os níveis mudados.
- Regras da casa: `lint.lint_house_rules` (ver app/checker/house.py).

O checker e o deployer leem a configuração a cada check (`load`): a mudança vale para o próximo, sem reiniciar nada.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from psycopg import Connection

OFF, WARNING, ERROR = "off", "warning", "error"
LEVELS = (OFF, WARNING, ERROR)
IRREVERSIBLE = "irreversible"
SYNTAX_ERROR = "syntax-error"

# Grupo → (regra, o que confere, nível de fábrica).
GROUPS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "Trava e reescrita de tabela": (
        ("adding-required-field", "Coluna obrigatória nova sem default: falha se a tabela já tem linhas", ERROR),
        ("adding-not-nullable-field", "SET NOT NULL: varre a tabela com trava", WARNING),
        ("adding-field-with-default", "Coluna com default que reescreve a tabela", WARNING),
        ("adding-foreign-key-constraint", "Chave estrangeira sem NOT VALID: trava as duas tabelas", WARNING),
        ("adding-serial-primary-key-field", "Chave primária nova: cria o índice com a tabela travada", WARNING),
        ("constraint-missing-not-valid", "Restrição sem NOT VALID: varre a tabela com trava", WARNING),
        ("disallowed-unique-constraint", "Restrição única direta: trava a tabela enquanto cria o índice", WARNING),
        ("changing-column-type", "Mudança de tipo: pode reescrever a tabela", WARNING),
        ("require-concurrent-index-creation", "Índice criado sem CONCURRENTLY: trava as escritas", WARNING),
        ("require-concurrent-index-deletion", "Índice apagado sem CONCURRENTLY: trava a tabela", WARNING),
        ("require-concurrent-partition-detach", "Partição solta sem CONCURRENTLY", WARNING),
        ("require-concurrent-reindex", "REINDEX sem CONCURRENTLY", WARNING),
        ("prefer-repack", "VACUUM FULL ou CLUSTER: trava a tabela toda", WARNING),
        ("require-lock-timeout", "Migration sem lock_timeout", OFF),
        ("require-statement-timeout", "Migration sem statement_timeout", OFF),
    ),
    "Quebra de compatibilidade": (
        (SYNTAX_ERROR, "O SQL não é válido", ERROR),
        ("renaming-column", "Renomear coluna", WARNING),
        ("renaming-table", "Renomear tabela", WARNING),
        ("renaming-object", "Renomear outro objeto", WARNING),
        ("ban-drop-not-null", "Tirar o NOT NULL", WARNING),
        ("ban-drop-default", "Tirar o default", WARNING),
        ("ban-set-default", "Mudar o default", OFF),
        ("ban-set-schema", "Mudar o objeto de schema", WARNING),
        ("ban-drop-generated-expression", "Tirar a expressão de coluna gerada", WARNING),
        ("ban-alter-generated-expression", "Mudar a expressão de coluna gerada", OFF),
        ("ban-alter-identity", "Mudar a identity da coluna", WARNING),
        ("ban-new-write-restriction", "Restrição nova que pode recusar escritas do app", OFF),
        ("ban-add-column", "Coluna nova", OFF),
        ("ban-add-enum-value", "Valor novo num enum", OFF),
        ("ban-add-composite-attribute", "Atributo novo num tipo composto", OFF),
        ("ban-create-domain-with-constraint", "Domain criado com restrição", WARNING),
        ("ban-alter-domain-with-add-constraint", "Restrição nova num domain", WARNING),
    ),
    "Apagar objetos e dados": (
        (IRREVERSIBLE, "DROP de tabela, coluna ou schema e TRUNCATE: pede a confirmação do DBA", WARNING),
        ("ban-drop-table", "Apagar tabela (a irreversible já acusa)", OFF),
        ("ban-drop-column", "Apagar coluna (a irreversible já acusa)", OFF),
        ("ban-drop-schema", "Apagar schema (a irreversible já acusa)", OFF),
        ("ban-drop-database", "Apagar banco", WARNING),
        ("ban-truncate-cascade", "TRUNCATE ... CASCADE", WARNING),
        ("ban-drop-constraint", "Apagar restrição", WARNING),
        ("ban-drop-index", "Apagar índice", OFF),
        ("ban-drop-view", "Apagar view", WARNING),
        ("ban-drop-function", "Apagar function", WARNING),
        ("ban-drop-trigger", "Apagar trigger", OFF),
        ("ban-drop-type", "Apagar tipo", WARNING),
        ("ban-drop-domain", "Apagar domain", WARNING),
        ("ban-drop-sequence", "Apagar sequence", WARNING),
        ("ban-drop-extension", "Apagar extensão", WARNING),
        ("ban-drop-policy", "Apagar policy", OFF),
    ),
    "Estilo e tipos": (
        ("prefer-text-field", "Preferir text a varchar(n)", OFF),
        ("prefer-bigint-over-int", "Preferir bigint a integer", OFF),
        ("prefer-bigint-over-smallint", "Preferir bigint a smallint", OFF),
        ("prefer-identity", "Preferir identity a serial", WARNING),
        ("prefer-timestamp-tz", "Preferir timestamptz a timestamp", OFF),
        ("ban-char-field", "Não usar char(n)", OFF),
        ("prefer-robust-stmts", "Usar IF EXISTS e IF NOT EXISTS", OFF),
        ("require-table-schema", "Escrever o schema no nome da tabela", OFF),
        ("require-enum-value-ordering", "Valor de enum novo sem BEFORE ou AFTER", WARNING),
        ("identifier-too-long", "Nome com mais de 63 bytes: o Postgres corta", WARNING),
        ("ban-duplicate-column-assignments", "A mesma coluna atribuída duas vezes", WARNING),
    ),
    "Transação": (
        ("transaction-nesting", "BEGIN ou COMMIT dentro da migration", WARNING),
        ("ban-concurrent-index-creation-in-transaction", "CONCURRENTLY dentro de transação", WARNING),
        ("ban-uncommitted-transaction", "Transação aberta e não fechada", WARNING),
    ),
    "Segurança e configuração": (
        ("ban-disable-trigger", "Desligar trigger", OFF),
        ("ban-revoke", "Tirar permissão com REVOKE", OFF),
        ("ban-create-policy", "Criar policy", OFF),
        ("ban-alter-policy-condition", "Mudar a condição de uma policy", OFF),
        ("ban-alter-policy-roles", "Mudar os papéis de uma policy", OFF),
        ("ban-alter-row-level-security", "Mudar a segurança por linha", OFF),
        ("ban-replace-view-function", "Substituir view ou function com OR REPLACE", OFF),
        ("ban-alter-function-options", "Mudar opções de function", OFF),
        ("ban-alter-view-options", "Mudar opções de view", OFF),
        ("ban-alter-role-options", "Mudar opções de papel", OFF),
        ("ban-alter-database-options", "Mudar opções do banco", OFF),
        ("ban-alter-system-options", "ALTER SYSTEM", OFF),
        ("ban-alter-extension", "Mudar extensão", OFF),
        ("ban-alter-sequence-values", "Mudar os valores de uma sequence", OFF),
        ("ban-replica-identity", "Mudar a replica identity", OFF),
        ("ban-detach-inheritance", "Soltar herança de tabela", OFF),
    ),
}
DEFAULTS: dict[str, str] = {key: level for rules in GROUPS.values() for key, _, level in rules}
# Níveis travados: sem a irreversible o DBA não confirma o DROP; o erro de sintaxe o Squawk acusa sempre.
ALLOWED: dict[str, tuple[str, ...]] = {IRREVERSIBLE: (WARNING, ERROR), SYNTAX_ERROR: (ERROR,)}
SQUAWK_RULES = tuple(k for k in DEFAULTS if k not in ALLOWED)

HOUSE_COLS = "key, name, target, kind, params, pattern, message, level"


def allowed(key: str) -> tuple[str, ...]:
    return ALLOWED.get(key, LEVELS)


@dataclass(frozen=True)
class LintConfig:
    changed: dict[str, str] = field(default_factory=dict)    # só o que difere da fábrica
    house: list[dict[str, Any]] = field(default_factory=list)

    def level(self, key: str) -> str:
        """Regra que não está no catálogo (um Squawk mais novo) vale como aviso."""
        return self.changed.get(key) or DEFAULTS.get(key, WARNING)


def load(conn: Connection) -> LintConfig:
    """A configuração de agora. A conexão tem que devolver dicionários (`dict_row`), como as do hub."""
    levels = {r["rule_key"]: r["level"] for r in conn.execute("SELECT rule_key, level FROM lint_levels").fetchall()
              if r["rule_key"] in DEFAULTS and r["level"] in allowed(r["rule_key"])}
    house = conn.execute(f"SELECT {HOUSE_COLS} FROM lint_house_rules WHERE level <> 'off' ORDER BY target, key").fetchall()
    return LintConfig(levels, house)
