"""Monta a mensagem do Discord a partir do template de uma regra e dos valores de um evento.

Dois layouts:
- `v2` (layout novo, Components V2): um bloco com a barra de cor, o título (`### emoji [título](link)`) e a descrição,
  os detalhes, a imagem, uma divisória e o rodapé com a data e a hora do alerta; o texto acima do card vai num bloco
  de texto solto (é ali que as menções notificam). Os botões de link vão logo abaixo do bloco.
- `embed` (layout antigo): `content` (texto acima, onde as menções notificam) e um embed com autor, título, descrição,
  campos, miniatura, imagem, rodapé e timestamp.

`{{variável}}` é só troca de texto (sem lógica). Variável que não existe fica como está (a tela não deixa salvar).
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

COMPONENTS_V2 = 1 << 15
ROW, BUTTON, SECTION, TEXT, THUMBNAIL, GALLERY, DIVIDER_T, CONTAINER = 1, 2, 9, 10, 11, 12, 14, 17
DIVIDER = {"type": DIVIDER_T, "divider": True, "spacing": 1}
NO_MENTIONS: dict[str, Any] = {"parse": []}
# O Discord aceita até 40 componentes por mensagem no layout novo: nos eventos em lista, até 10 itens.
MAX_LIST = 10
VAR = re.compile(r"\{\{\s*([a-z_][a-z0-9_.]*)\s*\}\}")
TEST_LINE = "-# Mensagem de teste do Hub de Migrations"


def placeholders(text: str) -> set[str]:
    return set(VAR.findall(text or ""))


def fill(text: str, values: dict[str, str]) -> str:
    return VAR.sub(lambda m: values.get(m[1], m[0]), text or "")


def cut(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def code(text: str) -> str:
    return f"```\n{cut(text.replace('```', chr(39) * 3), 1000)}\n```"  # ``` no texto fecharia o bloco


def quote(text: str) -> str:
    return cut("\n".join(f"> {line}" for line in text.splitlines() or [""]), 1024)


def absolute(base: str, path: str) -> str | None:
    """O Discord só aceita endereço absoluto: sem HUB_PUBLIC_URL, sem link nem botão."""
    return f"{base}{path}" if base.startswith(("http://", "https://")) else None


def emoji_text(emoji: dict | None) -> str:
    if not emoji:
        return ""
    if emoji.get("id"):
        return f"<{'a' if emoji.get('animated') else ''}:{emoji['name']}:{emoji['id']}>"
    return emoji.get("unicode") or ""


def emoji_obj(emoji: dict | None) -> dict | None:
    if not emoji:
        return None
    if emoji.get("id"):
        return {"id": emoji["id"], "name": emoji["name"], "animated": bool(emoji.get("animated"))}
    return {"name": emoji["unicode"]} if emoji.get("unicode") else None


def buttons(items: list[tuple[str, str | None, dict | None]]) -> list[dict]:
    """Botões de link (style 5) numa action row; sem endereço absoluto o botão sai."""
    out = []
    for label, url, emoji in items:
        if not url:
            continue
        b: dict[str, Any] = {"type": BUTTON, "style": 5, "label": cut(label, 80), "url": url}
        if emoji_obj(emoji):
            b["emoji"] = emoji_obj(emoji)
        out.append(b)
    return [{"type": ROW, "components": out}] if out else []


def footer_line(text: str, timestamp: bool, now: datetime) -> str:
    stamp = int(now.timestamp())
    parts = [p for p in (text.strip(), f"<t:{stamp}:d> às <t:{stamp}:t>" if timestamp else "") if p]
    return "-# " + " · ".join(parts) if parts else ""


def _detail_texts(details: list[dict], values: dict[str, str]) -> list[tuple[str, str, str, bool]]:
    """(kind, name, value, inline) já com as variáveis trocadas; detalhe com valor vazio sai."""
    out = []
    for d in details:
        value = fill(d.get("value", ""), values).strip()
        if value:
            out.append((d.get("kind", "field"), fill(d.get("name", ""), values).strip(), value, bool(d.get("inline"))))
    return out


def _v2_details(items: list[tuple[str, str, str, bool]]) -> list[str]:
    """No layout novo cada detalhe vira um texto; campos lado a lado seguidos viram uma linha só, com ` · `."""
    out: list[str] = []
    i = 0
    while i < len(items):
        kind, name, value, inline = items[i]
        if kind == "field" and inline:
            row = []
            while i < len(items) and items[i][0] == "field" and items[i][3]:
                _, n, v, _ = items[i]
                row.append(f"**{n}** {v}" if n else v)
                i += 1
            out.append(" · ".join(row))
            continue
        head = f"**{name}**\n" if name else ""
        body = {"quote": quote, "code": code}.get(kind, lambda x: x)(value)
        out.append(head + body if kind != "text" else body)
        i += 1
    return out


def _embed_value(kind: str, value: str) -> str:
    return cut({"quote": quote, "code": code}.get(kind, lambda x: x)(value), 1024)


def render(template: dict, values: dict[str, str], links: dict[str, str | None], now: datetime, *,
           allowed_mentions: dict | None = None, items: list[tuple[dict[str, str], str | None]] | None = None,
           more: int = 0, test: bool = False) -> dict:
    """A mensagem pronta para `POST /channels/{id}/messages`.

    `links`: link do evento → endereço absoluto (ou None, sem HUB_PUBLIC_URL). `items`: nos eventos em lista,
    os valores de cada item e o link do botão Abrir dele; `more`: quantos ficaram de fora.
    """
    t = template
    emoji = emoji_text(t.get("emoji"))
    title = cut(fill(t.get("title", ""), values).strip(), 200)
    url = links.get(t.get("title_link") or "")
    description = "\n".join(line.strip() for line in fill(t.get("description", ""), values).strip().splitlines())
    content = fill(t.get("content", ""), values).strip()
    details = _detail_texts(t.get("details") or [], values)
    thumb = fill(t.get("thumbnail", ""), values).strip()
    image = fill(t.get("image", ""), values).strip()
    thumb = thumb if thumb.startswith("https://") else ""
    image = image if image.startswith("https://") else ""
    foot = t.get("footer") or {}
    color = t.get("color")
    row = buttons([(fill(b["label"], values), links.get(b.get("link") or "") or (b.get("url") or None), b.get("emoji"))
                   for b in t.get("buttons") or []])
    mentions = allowed_mentions if allowed_mentions is not None else NO_MENTIONS

    if t.get("layout") == "embed":
        embed: dict[str, Any] = {}
        if color is not None:
            embed["color"] = color
        if t.get("author"):
            embed["author"] = {"name": cut(fill(t["author"], values).strip(), 256)}
        if title:
            embed["title"] = cut(f"{emoji} {title}" if emoji else title, 256)
            if url:
                embed["url"] = url
        desc = description
        if items is not None:
            lines = [fill(t.get("item", ""), v) + (f" · [Abrir]({link})" if link else "") for v, link in items[:MAX_LIST]]
            if more:
                lines.append(f"-# e mais {more}")
            desc = "\n\n".join(x for x in (desc, "\n".join(lines)) if x)
        if desc:
            embed["description"] = cut(desc, 4096)
        if details:
            embed["fields"] = [{"name": cut(n, 256) or "​", "value": _embed_value(k, v), "inline": i}
                               for k, n, v, i in details][:25]
        if thumb:
            embed["thumbnail"] = {"url": thumb}
        if image:
            embed["image"] = {"url": image}
        if foot.get("text", "").strip():
            embed["footer"] = {"text": cut(fill(foot["text"], values).strip(), 2048)}
        if foot.get("timestamp"):
            embed["timestamp"] = now.isoformat()
        msg: dict[str, Any] = {"embeds": [embed], "allowed_mentions": mentions}
        top = "\n".join(x for x in (TEST_LINE if test else "", content) if x)
        if top:
            msg["content"] = cut(top, 2000)
        if row:
            msg["components"] = row
        return msg

    head = ""
    if title:
        safe = title.replace("[", "\\[").replace("]", "\\]")  # [ ] quebraria o link do markdown
        head = f"### {emoji + ' ' if emoji else ''}" + (f"[{safe}]({url})" if url else safe)
    head = "\n".join(x for x in (head, description) if x)
    body: list[dict] = []
    if head:
        text = {"type": TEXT, "content": cut(head, 4000)}
        body.append({"type": SECTION, "components": [text], "accessory": {"type": THUMBNAIL, "media": {"url": thumb}}}
                    if thumb else text)
    if items is not None:
        body.append(DIVIDER)
        for v, link in items[:MAX_LIST]:
            text = {"type": TEXT, "content": cut(fill(t.get("item", ""), v), 1000)}
            body.append({"type": SECTION, "components": [text],
                         "accessory": {"type": BUTTON, "style": 5, "label": "Abrir", "url": link}} if link else text)
        if more:
            body.append({"type": TEXT, "content": f"-# e mais {more} na fila"})
    body += [{"type": TEXT, "content": cut(x, 4000)} for x in _v2_details(details)]
    if image:
        body.append({"type": GALLERY, "items": [{"media": {"url": image}}]})
    line = footer_line(fill(foot.get("text", ""), values), bool(foot.get("timestamp")), now)
    if line:
        body += [DIVIDER, {"type": TEXT, "content": line}]
    box: dict[str, Any] = {"type": CONTAINER, "components": body}
    if color is not None:
        box["accent_color"] = color
    top = [{"type": TEXT, "content": cut(x, 2000)} for x in (TEST_LINE if test else "", content) if x]
    return {"flags": COMPONENTS_V2, "components": [*top, box, *row], "allowed_mentions": mentions}
