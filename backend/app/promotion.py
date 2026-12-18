"""Promoção entre ambientes: a ordem em que uma versão vai para os bancos (dev → stg → prod).

o banco de um cliente num ambiente só recebe a versão depois do banco do mesmo cliente no ambiente anterior (o mais
próximo abaixo em que o cliente tem banco ativo). Vale também para a do whitelabel: cada cliente anda sozinho, então o
flamengo/prod não espera o stg de outro cliente.

O rollback não tem trava. Um DBA fura a ordem com motivo (`deployments.override_reason`).
"""
from __future__ import annotations

from typing import Any, Iterable

from psycopg import Connection

from .generation import ENVIRONMENTS

MAX_NAMES = 3


def _names(targets: Iterable[dict[str, Any]]) -> str:
    names = [f"{t['client']}/{t['environment']}" for t in targets]
    return ", ".join(names[:MAX_NAMES]) + (f" e mais {len(names) - MAX_NAMES}" if len(names) > MAX_NAMES else "")


def blocked_reason(target: dict[str, Any], scope: str, migration_id: int, targets: list[dict[str, Any]],
                   applied: set[tuple[int, int]]) -> str | None:
    """Por que a versão (migration `migration_id`, do `scope`) ainda não pode ir para o banco `target`; None se pode.

    `targets`: os bancos ativos (id, client, environment). `applied`: {(target_database_id, migration_id)}.
    """
    mine = [t for t in targets if t["client"] == target["client"]]
    lower = ENVIRONMENTS[:ENVIRONMENTS.index(target["environment"])]
    prev = next((e for e in reversed(lower) if any(t["environment"] == e for t in mine)), None)
    if prev is None:
        return None
    waiting = [t for t in mine if t["environment"] == prev and (t["id"], migration_id) not in applied]
    return f"espera {prev}: falta em {_names(waiting)}" if waiting else None


def load(conn: Connection) -> tuple[list[dict[str, Any]], set[tuple[int, int]]]:
    """Os bancos ativos e o que já está aplicado em cada um."""
    targets = conn.execute("SELECT id, client, environment FROM target_databases WHERE is_active "
                           "ORDER BY client, environment, id").fetchall()
    applied = {(a["target_database_id"], a["migration_id"])
               for a in conn.execute("SELECT target_database_id, migration_id FROM applied_migrations")}
    return targets, applied
