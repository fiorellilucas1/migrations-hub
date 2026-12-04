"""Promoção entre ambientes: a ordem em que uma versão pode ir para cada banco.

Só vale para versões cujo escopo não fixa o ambiente (`whitelabel`, `<cliente>`):

- `<cliente>`: o banco do cliente num ambiente só recebe a versão depois do banco dele no ambiente anterior
  (o mais próximo abaixo, na ordem dev → stg → prod, em que o cliente tem banco ativo);
- `whitelabel`: um banco só recebe a versão depois de todos os bancos ativos do ambiente anterior (o mais próximo
  abaixo com algum banco ativo).

Ondas: numa versão do whitelabel (`whitelabel` ou `whitelabel:<ambiente>`), o banco da onda N só recebe depois de
todos os bancos da onda menor do mesmo ambiente.

O rollback não tem trava. Um DBA fura a ordem com motivo (`deployments.override_reason`).
"""
from __future__ import annotations

from typing import Any, Iterable

from psycopg import Connection

from .generation import ENVIRONMENTS, SHARED, scope_parts

MAX_NAMES = 3


def _names(targets: Iterable[dict[str, Any]]) -> str:
    names = [f"{t['client']}/{t['environment']}" for t in targets]
    return ", ".join(names[:MAX_NAMES]) + (f" e mais {len(names) - MAX_NAMES}" if len(names) > MAX_NAMES else "")


def blocked_reason(target: dict[str, Any], scope: str, migration_id: int, targets: list[dict[str, Any]],
                   applied: set[tuple[int, int]]) -> str | None:
    """Por que a versão (migration `migration_id`, do `scope`) ainda não pode ir para o banco `target`; None se pode.

    `targets`: os bancos ativos (id, client, environment, wave). `applied`: {(target_database_id, migration_id)}.
    """
    client, env = scope_parts(scope)
    missing = lambda ts: [t for t in ts if (t["id"], migration_id) not in applied]  # noqa: E731
    reasons = []
    if env is None:
        mine = [t for t in targets if client == SHARED or t["client"] == target["client"]]
        lower = ENVIRONMENTS[:ENVIRONMENTS.index(target["environment"])]
        prev = next((e for e in reversed(lower) if any(t["environment"] == e for t in mine)), None)
        if prev is not None:
            waiting = missing(t for t in mine if t["environment"] == prev)
            if waiting:
                reasons.append(f"espera {prev}: falta em {_names(waiting)}")
    if client == SHARED:
        same_env = [t for t in targets if t["environment"] == target["environment"] and t["wave"] < target["wave"]]
        waiting = missing(same_env)
        if waiting:
            reasons.append(f"espera a onda {min(t['wave'] for t in waiting)} de {target['environment']}: "
                           f"falta em {_names(waiting)}")
    return "; ".join(reasons) or None


def load(conn: Connection) -> tuple[list[dict[str, Any]], set[tuple[int, int]]]:
    """Os bancos ativos e o que já está aplicado em cada um."""
    targets = conn.execute("SELECT id, client, environment, wave FROM target_databases WHERE is_active "
                           "ORDER BY client, environment, id").fetchall()
    applied = {(a["target_database_id"], a["migration_id"])
               for a in conn.execute("SELECT target_database_id, migration_id FROM applied_migrations")}
    return targets, applied
