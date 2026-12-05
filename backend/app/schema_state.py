"""Estado das colunas de um escopo (tabela `scope_schema`, escrita pelo runner) para a geração do modo guiado."""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from .generation import fact_keys


# Os escopos que o hub conhece: `whitelabel`, cada cliente com banco ativo, os usados em requisições e os com v0
# registrada. GET /scopes lista estes, e o runner lê o schema (v0 + versões) de cada um.
KNOWN_SCOPES = """
    SELECT 'whitelabel' AS scope
    UNION SELECT DISTINCT client FROM target_databases WHERE is_active
    UNION SELECT DISTINCT scope FROM requests
    UNION SELECT DISTINCT scope FROM baselines
"""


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
