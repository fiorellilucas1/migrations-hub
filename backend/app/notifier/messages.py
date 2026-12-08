"""As mensagens do bot, no formato da API do Discord (embed + botão de link). Referência visual: o design aprovado
"Alertas do Hub de Migrations no Discord"."""
from __future__ import annotations

from datetime import datetime
from typing import Any

BLUE, RED, GREEN, AMBER, PURPLE = 0x5865F2, 0xED4245, 0x23A55A, 0xF0B232, 0x8957E5
FOOTER = {"text": "Hub de Migrations"}
NO_MENTIONS: dict[str, Any] = {"parse": []}
MAX_LIST = 15


def _cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def _code(text: str) -> str:
    return f"```\n{_cut(text.replace('```', chr(39) * 3), 1000)}\n```"  # ``` no texto fecharia o bloco


def _quote(text: str) -> str:
    return _cut("\n".join(f"> {line}" for line in text.splitlines() or [""]), 1024)


def _who(person: dict | None) -> str:
    """Menção no Discord se a pessoa vinculou a conta; senão o login do GitHub em negrito."""
    if not person:
        return "Alguém"
    return f"<@{person['discord_user_id']}>" if person.get("discord_user_id") else f"**{person['github_login']}**"


def _buttons(*links: tuple[str, str | None]) -> list[dict]:
    """Botões de link (style 5). O Discord só aceita endereço absoluto: sem HUB_PUBLIC_URL, sem botão."""
    items = [{"type": 2, "style": 5, "label": label, "url": url} for label, url in links if url]
    return [{"type": 1, "components": items}] if items else []


def _url(base: str, path: str) -> str | None:
    return f"{base}{path}" if base.startswith(("http://", "https://")) else None


def dm(event: str, request: dict, payload: dict, by: dict | None, base_url: str, now: datetime) -> dict:
    """A DM de quem pediu a requisição, para cada evento de hub.notifications."""
    rid = request["id"]
    link = _url(base_url, f"/requests/{rid}")
    fix = ("Corrigir requisição", _url(base_url, f"/requests/{rid}/edit"))
    open_ = ("Abrir requisição", link)
    scope = {"name": "Escopo", "value": f"`{request['scope']}`" if request.get("scope") else "—", "inline": True}
    fields: list[dict] = []
    if event == "awaiting_dba":
        color, button = BLUE, open_
        desc = "Os testes passaram e sua requisição entrou na **Fila do DBA**. Agora é aguardar a aprovação."
        fields = [scope, {"name": "Testes", "value": "Passaram", "inline": True}]
    elif event == "rejected_auto":
        color, button = RED, fix
        desc = "O teste automático reprovou sua requisição antes de ela chegar ao DBA."
        fields = [{"name": "Motivo", "value": _code(payload.get("reason") or "Checks reprovaram.")}]
    elif event == "approved":
        color, button = GREEN, open_
        desc = "Sua requisição foi **aprovada**. O próximo passo é o merge."
        fields = [{"name": "Aprovada por", "value": _who(by), "inline": True}, scope]
    elif event == "rejected_dba":
        color, button = RED, fix
        desc = f"{_who(by)} reprovou sua requisição."
        fields = [{"name": "Motivo", "value": _quote(payload.get("reason") or "Sem motivo informado.")}]
    elif event == "generation_failed":
        color, button = AMBER, fix
        desc = "Não deu pra gerar a migration a partir do seu pedido."
        fields = [{"name": "Erro", "value": _code(payload.get("error") or "Erro desconhecido.")}]
    elif event == "merged":
        color, button = PURPLE, open_
        desc = f"{_who(by)} fez o merge da sua requisição. Ela já pode ir para o deploy."
        if payload.get("version") is not None:
            fields = [{"name": "Versão", "value": str(payload["version"]), "inline": True}]
    else:
        raise ValueError(f"evento desconhecido: {event}")
    embed = {"title": _cut(f"#{rid} · {request['title']}", 256), "description": desc, "color": color,
             "fields": fields, "footer": FOOTER, "timestamp": now.isoformat()}
    if link:
        embed["url"] = link
    return {"embeds": [embed], "components": _buttons(button), "allowed_mentions": NO_MENTIONS}


def reminder(items: list[dict], role_id: str, stale_hours: float, base_url: str, now: datetime) -> dict:
    """Lembrete no canal: as requisições paradas na Fila do DBA, marcando o cargo. `items`: id, title, hours."""
    n = len(items)
    what = "1 requisição" if n == 1 else f"{n} requisições"
    mention = f"<@&{role_id}> " if role_id else ""
    lines = [f"`#{i['id']}` {_cut(i['title'], 80)} · {int(i['hours'])} h úteis" for i in items[:MAX_LIST]]
    if n > MAX_LIST:
        lines.append(f"e mais {n - MAX_LIST}")
    queue = _url(base_url, "/review")
    embed = {"title": "Fila do DBA", "description": "\n".join(lines), "color": AMBER, "footer": FOOTER,
             "timestamp": now.isoformat()}
    if queue:
        embed["url"] = queue
    hours = f"{stale_hours:g}"
    return {"content": f"{mention}{what} na Fila do DBA há mais de {hours} h úteis", "embeds": [embed],
            "components": _buttons(("Abrir Fila do DBA", queue)),
            "allowed_mentions": {"parse": [], "roles": [role_id] if role_id else []}}


def dm_blocked(discord_user_id: str, base_url: str) -> dict:
    """Aviso no canal quando a DM não chega. Nunca leva o conteúdo da DM: só diz que tentou."""
    return {"content": f"<@{discord_user_id}> tentei te mandar uma mensagem, mas suas DMs estão fechadas pra este "
                       "servidor. Libere as mensagens diretas pra receber os avisos das suas requisições.",
            "components": _buttons(("Abrir minhas requisições", _url(base_url, "/"))),
            "allowed_mentions": {"parse": [], "users": [discord_user_id]}}
