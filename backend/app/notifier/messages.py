"""Mensagens fixas do bot. As mensagens dos alertas vêm das regras (app.alerts.render); aqui fica só o aviso de DM
fechada, que é do próprio hub e nunca leva o conteúdo da DM."""
from __future__ import annotations

from ..alerts.render import absolute, buttons


def dm_blocked(discord_user_id: str, base_url: str) -> dict:
    """Aviso no canal do sistema quando a DM não chega. Nunca leva o conteúdo da DM: só diz que tentou."""
    return {"content": f"<@{discord_user_id}> tentei te mandar uma mensagem, mas suas DMs estão fechadas pra este "
                       "servidor. Libere as mensagens diretas pra receber os avisos do hub.",
            "components": buttons([("Abrir minhas requisições", absolute(base_url, "/"), None)]),
            "allowed_mentions": {"parse": [], "users": [discord_user_id]}}
