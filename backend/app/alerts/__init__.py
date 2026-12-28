"""Alertas configuráveis do Discord (Gestão > Alertas).

O código do hub só chama `emit` onde a coisa acontece, na mesma transação da mudança: se a mudança é desfeita, o
evento também é. O hub-notifier (app.notifier) cruza cada evento com as regras ativas (notify.alert_rules), monta a
mensagem de cada uma (app.alerts.render) e grava as entregas em notify.notifications.

- catálogo de eventos, variáveis e links: app.alerts.catalog
- formato do template e validação: app.alerts.template
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

from .catalog import BY_KEY


def emit(conn: Connection, event: str, *, request_id: int | None = None, deployment_id: int | None = None,
         target_database_id: int | None = None, drift_check_id: int | None = None, drift_fix_id: int | None = None,
         actor_id: int | None = None, subject_user_id: int | None = None, **payload: Any) -> None:
    """Grava o evento para o notifier. Só grava se existe regra ativa para ele (sem regra, ninguém lê)."""
    if event not in BY_KEY:
        raise ValueError(f"evento desconhecido: {event}")
    conn.execute(
        """INSERT INTO alert_events (event, request_id, deployment_id, target_database_id, drift_check_id,
                                     drift_fix_id, actor_user_id, subject_user_id, payload)
           SELECT %s, %s, %s, %s, %s, %s, %s, %s, %s
           WHERE EXISTS (SELECT 1 FROM alert_rules WHERE enabled AND event = %s)""",
        (event, request_id, deployment_id, target_database_id, drift_check_id, drift_fix_id, actor_id,
         subject_user_id, Jsonb(payload), event))
