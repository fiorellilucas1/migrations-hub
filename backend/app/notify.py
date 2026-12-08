"""Avisos no Discord: o que as mudanças de status gravam em `hub.notifications`.

`enqueue` roda na mesma transação do UPDATE de status: se a mudança é desfeita, o aviso também é. Quem manda é o
`hub-notifier` (app.notifier). Só grava para quem pediu a requisição, está ativo e vinculou o Discord; sem vínculo
não há para onde mandar.
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection
from psycopg.types.json import Jsonb

EVENTS = ("awaiting_dba", "rejected_auto", "approved", "rejected_dba", "generation_failed", "merged")


def enqueue(conn: Connection, event: str, request_id: int, payload: dict[str, Any] | None = None) -> None:
    """Grava a DM de `event` para quem pediu `request_id`.

    `merged` só vai para quem não pode fazer merge (leitor e dev sem can_merge): quem pode, provavelmente fez.
    """
    if event not in EVENTS:
        raise ValueError(f"evento desconhecido: {event}")
    only_without_merge = "AND NOT u.can_merge" if event == "merged" else ""
    conn.execute(f"""INSERT INTO notifications (event, request_id, recipient_user_id, payload)
                     SELECT %s, r.id, u.id, %s FROM requests r JOIN users u ON u.id = r.requester_id
                     WHERE r.id = %s AND u.is_active AND u.discord_user_id IS NOT NULL {only_without_merge}""",
                 (event, Jsonb(payload or {}), request_id))
