"""As mensagens do bot, no layout novo do Discord (Components V2): um bloco com a barra de cor, o texto em markdown e
um rodapé com a data e a hora do alerta; os botões de link vão logo abaixo do bloco.

Cores: azul é informativo, vermelho é erro ou reprovação e verde é deu certo. O emoji da cor abre o título.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

BLUE, RED, GREEN = 0x5865F2, 0xED4245, 0x23A55A
EMOJI = {BLUE: "ℹ️", RED: "❌", GREEN: "✅"}
NO_MENTIONS: dict[str, Any] = {"parse": []}
COMPONENTS_V2 = 1 << 15
CONTAINER, SECTION, TEXT = 17, 9, 10
DIVIDER = {"type": 14, "divider": True, "spacing": 1}
# O Discord aceita até 40 componentes por mensagem no layout novo: no lembrete, 8 fixos + 3 por requisição listada.
MAX_LIST = 10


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


def _footer(now: datetime) -> dict:
    """Data e hora reais do alerta; o Discord mostra no fuso de quem lê."""
    stamp = int(now.timestamp())
    return {"type": TEXT, "content": f"-# Hub de Migrations · <t:{stamp}:d> às <t:{stamp}:t>"}


def _card(color: int, body: list[dict], now: datetime, *links: tuple[str, str | None]) -> list[dict]:
    return [{"type": CONTAINER, "accent_color": color, "components": [*body, DIVIDER, _footer(now)]}, *_buttons(*links)]


def dm(event: str, request: dict, payload: dict, by: dict | None, base_url: str, now: datetime) -> dict:
    """A DM de quem pediu a requisição, para cada evento de hub.notifications."""
    rid = request["id"]
    link = _url(base_url, f"/requests/{rid}")
    fix = ("Corrigir requisição", _url(base_url, f"/requests/{rid}/edit"))
    open_ = ("Abrir requisição", link)
    scope = f"**Escopo** `{request['scope']}`" if request.get("scope") else "**Escopo** —"
    detail: str | None = None
    if event == "awaiting_dba":
        color, button = BLUE, open_
        desc = "Os testes passaram e sua requisição entrou na **Fila do DBA**. Agora é aguardar a aprovação."
        detail = f"{scope} · **Testes** passaram"
    elif event == "rejected_auto":
        color, button = RED, fix
        desc = "O teste automático reprovou sua requisição antes de ela chegar ao DBA."
        detail = "**Motivo**\n" + _code(payload.get("reason") or "Checks reprovaram.")
    elif event == "approved":
        color, button = GREEN, open_
        desc = "Sua requisição foi **aprovada**. O próximo passo é o merge."
        detail = f"**Aprovada por** {_who(by)} · {scope}"
    elif event == "rejected_dba":
        color, button = RED, fix
        desc = f"{_who(by)} reprovou sua requisição."
        detail = "**Motivo**\n" + _quote(payload.get("reason") or "Sem motivo informado.")
    elif event == "generation_failed":
        color, button = RED, fix
        desc = "Não deu pra gerar a migration a partir do seu pedido."
        detail = "**Erro**\n" + _code(payload.get("error") or "Erro desconhecido.")
    elif event == "merged":
        color, button = BLUE, open_
        desc = f"{_who(by)} fez o merge da sua requisição. Ela já pode ir para o deploy."
        if payload.get("version") is not None:
            detail = f"**Versão** {payload['version']}"
    else:
        raise ValueError(f"evento desconhecido: {event}")
    title = _cut(f"#{rid} · {request['title']}", 200).replace("[", "\\[").replace("]", "\\]")  # [ ] quebraria o link
    head = f"### {EMOJI[color]} " + (f"[{title}]({link})" if link else title) + f"\n{desc}"
    body = [{"type": TEXT, "content": head}] + ([{"type": TEXT, "content": detail}] if detail else [])
    return {"flags": COMPONENTS_V2, "components": _card(color, body, now, button), "allowed_mentions": NO_MENTIONS}


def reminder(items: list[dict], role_id: str, stale_hours: float, base_url: str, now: datetime) -> dict:
    """Lembrete no canal: as requisições paradas na Fila do DBA, marcando o cargo. `items`: id, title, hours.

    Cada requisição vem com o botão Abrir do lado; passando de MAX_LIST, o resto vira "e mais N na fila".
    """
    n = len(items)
    what = "1 requisição" if n == 1 else f"{n} requisições"
    mention = f"<@&{role_id}> " if role_id else ""
    body: list[dict] = [
        {"type": TEXT, "content": f"### {EMOJI[BLUE]} Fila do DBA\n{mention}{what} na Fila do DBA há mais de "
                                  f"{stale_hours:g} h úteis"},
        DIVIDER,
    ]
    for i in items[:MAX_LIST]:
        text = {"type": TEXT, "content": f"`#{i['id']}` {_cut(i['title'], 90)}\n-# parada há {int(i['hours'])} h úteis"}
        link = _url(base_url, f"/requests/{i['id']}")
        body.append({"type": SECTION, "components": [text], "accessory": {"type": 2, "style": 5, "label": "Abrir",
                                                                         "url": link}} if link else text)
    if n > MAX_LIST:
        body.append({"type": TEXT, "content": f"-# e mais {n - MAX_LIST} na fila"})
    return {"flags": COMPONENTS_V2, "components": _card(BLUE, body, now, ("Abrir Fila do DBA", _url(base_url, "/review"))),
            "allowed_mentions": {"parse": [], "roles": [role_id] if role_id else []}}


def dm_blocked(discord_user_id: str, base_url: str) -> dict:
    """Aviso no canal quando a DM não chega. Nunca leva o conteúdo da DM: só diz que tentou."""
    return {"content": f"<@{discord_user_id}> tentei te mandar uma mensagem, mas suas DMs estão fechadas pra este "
                       "servidor. Libere as mensagens diretas pra receber os avisos das suas requisições.",
            "components": _buttons(("Abrir minhas requisições", _url(base_url, "/"))),
            "allowed_mentions": {"parse": [], "users": [discord_user_id]}}
