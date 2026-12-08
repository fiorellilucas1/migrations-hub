"""Foto do schema lida do catálogo do Postgres, para dizer se dois bancos têm o mesmo schema.

Neutro em relação a quem gerou o SQL: não depende do texto do `pg_dump` nem do `drift.py`. É o juiz do "voltou
igual?" quando a volta de um drift é testada numa cópia do banco.

Cobre schemas, tabelas (tipo, partição), colunas (tipo, NOT NULL, default, identity, gerada), ordem das colunas,
constraints, índices, views e materialized views, functions e procedures, triggers, sequences, enums e comentários
de tabela e de coluna. Fica de fora: permissões (GRANT), donos, extensões, estatísticas e as tabelas de controle do
Liquibase.
"""
from __future__ import annotations

from dataclasses import dataclass

from psycopg import Connection

_SQL = r"""
WITH ns AS (SELECT oid, nspname FROM pg_namespace
            WHERE nspname NOT IN ('pg_catalog', 'information_schema') AND nspname NOT LIKE 'pg\_toast%'
              AND nspname NOT LIKE 'pg\_temp%'),
rel AS (SELECT c.oid, c.relkind, c.relname, n.nspname, format('%I.%I', n.nspname, c.relname) AS id
        FROM pg_class c JOIN ns n ON n.oid = c.relnamespace
        WHERE c.relname NOT IN ('databasechangelog', 'databasechangeloglock')),
items(kind, ident, def) AS (
    SELECT 'schema', quote_ident(nspname), '' FROM ns
    UNION ALL
    SELECT 'relation', r.id, r.relkind::text || coalesce(' part=' || pg_get_partkeydef(r.oid), '')
           || coalesce(' bound=' || pg_get_expr(c.relpartbound, r.oid), '')
    FROM rel r JOIN pg_class c ON c.oid = r.oid WHERE r.relkind IN ('r', 'p', 'v', 'm', 'f')
    UNION ALL
    SELECT 'column', r.id || '.' || quote_ident(a.attname),
           format_type(a.atttypid, a.atttypmod) || CASE WHEN a.attnotnull THEN ' NOT NULL' ELSE '' END
           || coalesce(' DEFAULT ' || pg_get_expr(d.adbin, d.adrelid), '')
           || CASE a.attidentity WHEN 'a' THEN ' IDENTITY ALWAYS' WHEN 'd' THEN ' IDENTITY BY DEFAULT' ELSE '' END
           || CASE a.attgenerated WHEN 's' THEN ' GENERATED' ELSE '' END
    FROM rel r JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
    LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
    WHERE r.relkind IN ('r', 'p', 'f')
    UNION ALL
    SELECT 'column_order', r.id, string_agg(quote_ident(a.attname), ',' ORDER BY a.attnum)
    FROM rel r JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum > 0 AND NOT a.attisdropped
    WHERE r.relkind IN ('r', 'p', 'v', 'm') GROUP BY r.id
    UNION ALL
    SELECT 'constraint', r.id || '.' || quote_ident(co.conname), pg_get_constraintdef(co.oid)
    FROM pg_constraint co JOIN rel r ON r.oid = co.conrelid
    UNION ALL
    SELECT 'index', quote_ident(r.nspname) || '.' || quote_ident(i.relname), pg_get_indexdef(i.oid)
    FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid JOIN rel r ON r.oid = x.indrelid
    UNION ALL
    SELECT 'view', id, pg_get_viewdef(oid) FROM rel WHERE relkind IN ('v', 'm')
    UNION ALL
    SELECT 'function', format('%I.%I(%s)', n.nspname, p.proname, pg_get_function_identity_arguments(p.oid)),
           pg_get_functiondef(p.oid)
    FROM pg_proc p JOIN ns n ON n.oid = p.pronamespace
    WHERE p.prokind IN ('f', 'p')
      AND NOT EXISTS (SELECT 1 FROM pg_depend dp WHERE dp.objid = p.oid AND dp.deptype = 'e')
    UNION ALL
    SELECT 'trigger', r.id || '.' || quote_ident(t.tgname), pg_get_triggerdef(t.oid)
    FROM pg_trigger t JOIN rel r ON r.oid = t.tgrelid WHERE NOT t.tgisinternal
    UNION ALL
    SELECT 'sequence', format('%I.%I', schemaname, sequencename),
           format('%s start=%s increment=%s min=%s max=%s cycle=%s', data_type, start_value, increment_by,
                  min_value, max_value, cycle)
    FROM pg_sequences WHERE schemaname IN (SELECT nspname FROM ns)
    UNION ALL
    SELECT 'enum', format('%I.%I', n.nspname, t.typname), string_agg(e.enumlabel, ',' ORDER BY e.enumsortorder)
    FROM pg_type t JOIN ns n ON n.oid = t.typnamespace JOIN pg_enum e ON e.enumtypid = t.oid
    GROUP BY n.nspname, t.typname
    UNION ALL
    SELECT 'comment', r.id || coalesce('.' || quote_ident(a.attname), ''), ds.description
    FROM pg_description ds JOIN rel r ON r.oid = ds.objoid AND ds.classoid = 'pg_class'::regclass
    LEFT JOIN pg_attribute a ON a.attrelid = r.oid AND a.attnum = ds.objsubid AND ds.objsubid > 0
)
SELECT kind, ident, def FROM items
"""

Snapshot = dict[tuple[str, str], str]


@dataclass(frozen=True)
class Difference:
    kind: str                 # schema, relation, column, column_order, constraint, index, view, function, ...
    ident: str                # schema.objeto (e .coluna, .constraint, ...)
    expected: str | None      # None: o objeto não existe no esperado
    actual: str | None        # None: o objeto não existe no banco

    def __str__(self) -> str:
        if self.expected is None:
            return f"{self.kind} {self.ident}: a mais no banco"
        if self.actual is None:
            return f"{self.kind} {self.ident}: falta no banco"
        return f"{self.kind} {self.ident}: esperado {self.expected!r}, no banco {self.actual!r}"


def snapshot(conn: Connection) -> Snapshot:
    """A foto do schema do banco da conexão. Só leitura."""
    rows = conn.execute(_SQL).fetchall()
    out: Snapshot = {}
    for row in rows:
        kind, ident, definition = (row["kind"], row["ident"], row["def"]) if isinstance(row, dict) else row
        out[(kind, ident)] = definition or ""
    return out


def compare(expected: Snapshot, actual: Snapshot) -> list[Difference]:
    """O que o banco (`actual`) tem diferente do esperado, em ordem estável. Vazio: o mesmo schema."""
    return [Difference(k[0], k[1], expected.get(k), actual.get(k))
            for k in sorted(expected.keys() | actual.keys()) if expected.get(k) != actual.get(k)]


def only_column_order(diffs: list[Difference]) -> bool:
    """As diferenças são só a ordem física das colunas (ex.: coluna recriada no fim da tabela)."""
    return bool(diffs) and all(d.kind == "column_order" for d in diffs)
