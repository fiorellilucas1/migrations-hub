"""Estado das colunas de um escopo (tabela `scope_schema`, escrita pelo checker) para a geração do modo guiado."""
from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable

from psycopg import Connection

from .generation import fact_keys


# Os escopos que o hub conhece: os cadastrados (scope.scopes) e os usados em requisições. GET /scopes lista estes, e o
# checker lê o schema (v0 + versões) de cada um.
KNOWN_SCOPES = """
    SELECT name AS scope FROM scopes
    UNION SELECT DISTINCT scope FROM requests
"""


def schema_order(columns: Iterable[str], before: Iterable[str] = ()) -> list[str]:
    """Os schemas do escopo na ordem em que apareceram: os de antes no mesmo lugar (mesmo os que já saíram do banco) e os
    novos no fim. Os Diagramas dão a cor por essa ordem, então um schema novo não troca a cor de nenhum outro.

    Os que aparecem juntos (na primeira leitura, todos) entram por faixa de tamanho, os maiores primeiro, e por nome."""
    tables = Counter(schema for schema, _ in {tuple(key.split(".", 2)[:2]) for key in columns})
    known = list(dict.fromkeys(before))
    new = sorted(set(tables) - set(known), key=lambda s: (-math.floor(math.log(tables[s], 4) + 0.5), s))
    return known + new


def facts_for(conn: Connection, scope: str, mode: str, input: dict[str, Any]) -> tuple[dict | None, int | None]:
    """(fatos, versão da main) das colunas que as operações precisam.

    Sem operação que precise: ({}, None). Escopo ainda sem estado lido: (None, None), e a geração recusa.
    Coluna que não está no estado (criada na própria requisição ou inexistente) fica fora dos fatos.
    """
    keys = fact_keys(input.get("operations") or []) if mode == "guided" else []
    if not keys:
        return {}, None
    row = conn.execute("SELECT main_version, columns FROM scope_schema WHERE scope = %s", (scope,)).fetchone()
    if row is None:
        return None, None
    columns = row["columns"]
    return {k: columns[k] for k in keys if k in columns}, row["main_version"]
