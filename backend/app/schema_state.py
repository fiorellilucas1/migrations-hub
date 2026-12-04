"""Estado das colunas de um escopo (tabela `scope_schema`, escrita pelo runner) para a geração do modo guiado."""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from .generation import fact_keys


# Os escopos que o hub conhece: um por banco ativo (`<cliente>:<ambiente>`, menos os do whitelabel, que não têm escopo
# só deles), cada cliente com mais de um banco (`<cliente>`), `whitelabel:<ambiente>` de cada ambiente com banco e
# `whitelabel`, os usados em requisições e os com baseline. GET /scopes lista estes.
KNOWN_SCOPES = """
    SELECT client || ':' || environment AS scope FROM target_databases WHERE is_active AND client <> 'whitelabel'
    UNION SELECT client FROM target_databases WHERE is_active AND client <> 'whitelabel' GROUP BY client HAVING count(*) > 1
    UNION SELECT 'whitelabel:' || environment FROM target_databases WHERE is_active
    UNION SELECT 'whitelabel' FROM target_databases WHERE is_active
    UNION SELECT DISTINCT scope FROM requests
    UNION SELECT DISTINCT scope FROM baselines WHERE scope NOT LIKE 'whitelabel:%%'
"""

# O que o runner lê: os escopos acima e o schema de cada banco do whitelabel (`whitelabel@<ambiente>`, ver
# generation.state_key), que entra no comum dos escopos de vários bancos.
STATE_KEYS = KNOWN_SCOPES + """
    UNION SELECT 'whitelabel@' || environment FROM target_databases WHERE is_active AND client = 'whitelabel'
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
