"""Regra + evento → entregas. Usado pelo hub-notifier (eventos e lembretes) e pela API (Enviar teste)."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from psycopg import Connection

from .catalog import BY_KEY, LINKS, USER_COLS, Context, EventDef, mention, samples
from .render import NO_MENTIONS, absolute, render

MENTION_ID = re.compile(r"<@(\d+)>")
SAMPLE_IDS = {"request_id": 482, "target_database_id": 7}
# As variáveis que são menção de uma pessoa (montadas pelo hub, nunca texto de quem pediu).
PERSON_VARS = ("quem_pediu", "quem_fez", "usuario", "pessoas")


def links_for(ev: EventDef, ids: dict[str, Any], base_url: str) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for key in ev.links:
        try:
            out[key] = absolute(base_url, LINKS[key][1].format(**ids))
        except KeyError:
            out[key] = None
    return out


def users(conn: Connection, ids: list[int]) -> list[dict]:
    if not ids:
        return []
    rows = {r["id"]: r for r in conn.execute(f"SELECT {USER_COLS} FROM users WHERE id = ANY(%s)", (ids,)).fetchall()}
    return [rows[i] for i in ids if i in rows]


def mention_values(conn: Connection, rule: dict) -> dict[str, str]:
    """{{cargos}} e {{pessoas}}: o que a própria regra marca no canal."""
    people = [u for u in users(conn, list(rule.get("mention_user_ids") or [])) if u["is_active"]]
    return {"cargos": " ".join(f"<@&{r}>" for r in rule.get("role_ids") or []),
            "pessoas": " ".join(mention(u) for u in people)}


def channel_mentions(rule: dict, values: dict[str, str]) -> dict:
    """No canal, notificam só os cargos da regra e as pessoas das variáveis de pessoa (quem pediu, quem fez...).
    Nunca @everyone/@here, nem uma menção escrita num texto livre (título, motivo, erro)."""
    found = sorted({m for k in PERSON_VARS for m in MENTION_ID.findall(values.get(k) or "")})
    return {"parse": [], "roles": list(rule.get("role_ids") or []), "users": found}


def matches(rule: dict, ctx: Context) -> bool:
    c = rule.get("conditions") or {}
    f = ctx.facts
    for key, fact in (("scopes", "scope"), ("environments", "environment"), ("kinds", "kind"), ("colors", "color")):
        if c.get(key) and f.get(fact) not in c[key]:
            return False
    if c.get("skip_self") and ctx.actor and ctx.requester and ctx.actor["id"] == ctx.requester["id"]:
        return False
    if c.get("requester_without_merge") and ctx.requester and ctx.requester.get("can_merge"):
        return False
    return True


def dm_targets(conn: Connection, rule: dict, requester: dict | None, actor: dict | None) -> list[dict]:
    """Quem recebe DM: as pessoas da regra, quem pediu e quem fez (se a regra pede); uma vez cada."""
    ids = list(rule.get("user_ids") or [])
    if rule.get("dm_requester") and requester:
        ids.append(requester["id"])
    if rule.get("dm_actor") and actor:
        ids.append(actor["id"])
    return users(conn, list(dict.fromkeys(ids)))


def deliveries(conn: Connection, rule: dict, ev: EventDef, ctx: Context, base_url: str, now: datetime, *,
               items: list[tuple[dict[str, str], str | None]] | None = None, more: int = 0,
               test: bool = False) -> list[dict[str, Any]]:
    """As entregas de uma regra para um evento: o canal (com menções) e cada DM (sem notificar ninguém)."""
    values = {**ctx.vars, **mention_values(conn, rule)}
    links = links_for(ev, ctx.ids, base_url)
    out: list[dict[str, Any]] = []
    if rule.get("channel_id"):
        out.append({"kind": "channel", "channel_id": rule["channel_id"], "recipient_user_id": None,
                    "message": render(rule["template"], values, links, now, items=items, more=more, test=test,
                                      allowed_mentions=channel_mentions(rule, values))})
    targets = dm_targets(conn, rule, ctx.requester, ctx.actor)
    if targets:
        dm = render(rule["template"], values, links, now, items=items, more=more, test=test,
                    allowed_mentions=NO_MENTIONS)
        out += [{"kind": "dm", "channel_id": None, "recipient_user_id": u["id"], "message": dm} for u in targets]
    return out


def sample_context(ev: EventDef) -> Context:
    return Context(samples(ev), dict(SAMPLE_IDS))


def sample_items(ev: EventDef, base_url: str) -> list[tuple[dict[str, str], str | None]] | None:
    if not ev.item_vars:
        return None
    item = {v.key: v.sample for v in ev.item_vars}
    return [(item, absolute(base_url, f"/requests/{item.get('requisicao.id', '')}"))]


def event(key: str) -> EventDef:
    return BY_KEY[key]
