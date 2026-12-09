"""Gestão > Alertas: as regras de alerta do Discord (evento → destinos → mensagem). Só gestor (`can_manage_users`).

- `GET /alerts/catalog`: os eventos, as variáveis e os links de cada um (app/alerts/catalog.py).
- `GET|POST /alerts/rules` e `GET|PUT|PATCH|DELETE /alerts/rules/{id}`: as regras (o PATCH só liga e desliga).
- `GET /alerts/discord`: canais, cargos e emojis do servidor do bot (`HUB_DISCORD_GUILD_ID`), com 60 s de cache.
- `GET /alerts/people`: as pessoas ativas do hub, para receber DM ou ser marcadas no canal.
- `POST /alerts/test`: manda a mensagem de uma regra (salva ou não) com os valores de exemplo, direto pelo bot, sem
  passar pela fila: no canal da regra (com as menções dela) ou na DM de quem pediu o teste (sem marcar ninguém).

A validação da regra (destinos, variáveis, filtros do evento) é a do `RuleIn` (app/alerts/template.py); aqui só
entra o que precisa do banco: as pessoas citadas existem e estão ativas.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from psycopg import Connection
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ValidationError

from ..alerts import catalog, engine
from ..alerts.template import Conditions, RuleIn, Template
from ..auth import require_manager
from ..db import get_conn
from ..notifier.discord_api import TIMEOUT, Discord, DiscordError, DmBlocked, RateLimited

router = APIRouter(prefix="/alerts", tags=["alerts"])

CACHE_SECONDS = 60
TEXT_CHANNELS = (0, 5)  # canal de texto e canal de anúncios
CATEGORY = 4

RULE_COLS = """r.id, r.name, r.event, r.enabled, r.conditions, r.channel_id, r.role_ids, r.user_ids,
               r.mention_user_ids, r.dm_requester, r.dm_actor, r.template, r.params, r.seed_key, r.created_at,
               r.updated_at, u.github_login AS updated_by_login"""
RULE_FROM = "alert_rules r LEFT JOIN users u ON u.id = r.updated_by"


class EnabledIn(BaseModel):
    enabled: bool


class SendTest(BaseModel):
    rule: RuleIn
    target: Literal["channel", "me"]


# --- regras ----------------------------------------------------------------

def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _normalized(model: type[BaseModel], value: Any) -> Any:
    """Com todos os campos (as regras semeadas gravaram só o que usam). Se o gravado não valida, vai como está."""
    try:
        return model.model_validate(value or {}).model_dump()
    except ValidationError:
        return value


def _out(row: dict[str, Any]) -> dict[str, Any]:
    # params só com os números da regra: marcas internas (ex.: adopted_env do notifier) não vão para a tela.
    return {**row, "conditions": _normalized(Conditions, row["conditions"]),
            "template": _normalized(Template, row["template"]),
            "params": {k: v for k, v in (row["params"] or {}).items() if _number(v)}}


def _get(conn: Connection, rule_id: int) -> dict[str, Any]:
    row = conn.execute(f"SELECT {RULE_COLS} FROM {RULE_FROM} WHERE r.id = %s", (rule_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Regra de alerta {rule_id} não encontrada.")
    return _out(row)


def _check_people(conn: Connection, rule: RuleIn) -> None:
    ids = sorted(set(rule.user_ids) | set(rule.mention_user_ids))
    if not ids:
        return
    ok = {r["id"] for r in conn.execute("SELECT id FROM users WHERE id = ANY(%s) AND is_active", (ids,)).fetchall()}
    missing = [i for i in ids if i not in ok]
    if missing:
        raise HTTPException(400, f"Pessoa que não existe ou está desativada no hub: {', '.join(map(str, missing))}.")


def _name(rule: RuleIn) -> str:
    name = rule.name.strip()
    if not name:
        raise HTTPException(400, "Dê um nome para a regra.")
    return name


def _values(rule: RuleIn) -> tuple:
    return (rule.event, rule.enabled, Jsonb(rule.conditions.model_dump()), rule.channel_id, rule.role_ids,
            rule.user_ids, rule.mention_user_ids, rule.dm_requester, rule.dm_actor, Jsonb(rule.template.model_dump()))


@router.get("/catalog")
def get_catalog(user=Depends(require_manager)):
    return catalog.as_json()


@router.get("/rules")
def list_rules(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    rows = conn.execute(f"SELECT {RULE_COLS} FROM {RULE_FROM} ORDER BY lower(r.name), r.id").fetchall()
    return {"items": [_out(r) for r in rows]}


@router.post("/rules", status_code=201)
def create_rule(body: RuleIn, user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    name = _name(body)
    _check_people(conn, body)
    row = conn.execute(
        """INSERT INTO alert_rules (name, event, enabled, conditions, channel_id, role_ids, user_ids, mention_user_ids,
                                    dm_requester, dm_actor, template, params, created_by, updated_by)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (name, *_values(body), Jsonb(body.params), user["id"], user["id"])).fetchone()
    return _get(conn, row["id"])


@router.get("/rules/{rule_id}")
def get_rule(rule_id: int, user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    return _get(conn, rule_id)


@router.put("/rules/{rule_id}")
def update_rule(rule_id: int, body: RuleIn, user=Depends(require_manager),
                conn: Connection = Depends(get_conn, scope="function")):
    old = conn.execute("SELECT params FROM alert_rules WHERE id = %s FOR UPDATE", (rule_id,)).fetchone()
    if old is None:
        raise HTTPException(404, f"Regra de alerta {rule_id} não encontrada.")
    name = _name(body)
    _check_people(conn, body)
    # As marcas internas de params (que a tela não vê) ficam; os números vêm do que a tela mandou.
    params = {**{k: v for k, v in (old["params"] or {}).items() if not _number(v)}, **body.params}
    conn.execute(
        """UPDATE alert_rules SET name = %s, event = %s, enabled = %s, conditions = %s, channel_id = %s, role_ids = %s,
                                  user_ids = %s, mention_user_ids = %s, dm_requester = %s, dm_actor = %s, template = %s,
                                  params = %s, updated_by = %s, updated_at = now()
           WHERE id = %s""",
        (name, *_values(body), Jsonb(params), user["id"], rule_id))
    return _get(conn, rule_id)


@router.patch("/rules/{rule_id}")
def set_enabled(rule_id: int, body: EnabledIn, user=Depends(require_manager),
                conn: Connection = Depends(get_conn, scope="function")):
    row = conn.execute("""UPDATE alert_rules SET enabled = %s, updated_by = %s, updated_at = now()
                          WHERE id = %s RETURNING id""", (body.enabled, user["id"], rule_id)).fetchone()
    if row is None:
        raise HTTPException(404, f"Regra de alerta {rule_id} não encontrada.")
    return _get(conn, rule_id)


@router.delete("/rules/{rule_id}", status_code=204)
def delete_rule(rule_id: int, user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    if conn.execute("DELETE FROM alert_rules WHERE id = %s RETURNING id", (rule_id,)).fetchone() is None:
        raise HTTPException(404, f"Regra de alerta {rule_id} não encontrada.")
    return Response(status_code=204)


# --- pessoas ---------------------------------------------------------------

@router.get("/people")
def list_people(q: str | None = None, limit: int = Query(20, ge=1, le=50),
                ids: str | None = Query(None, pattern=r"^\d+(,\d+){0,99}$"), user=Depends(require_manager),
                conn: Connection = Depends(get_conn, scope="function")):
    if ids:  # os nomes das pessoas já gravadas numa regra, mesmo desativadas depois
        rows = conn.execute("SELECT id, github_login, name, discord_user_id FROM users WHERE id = ANY(%s) "
                            "ORDER BY lower(github_login), id", ([int(i) for i in ids.split(",")],)).fetchall()
        return {"items": rows}
    where, params = "WHERE is_active", []
    if q and q.strip():
        like = "%" + q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where, params = where + " AND (github_login ILIKE %s OR coalesce(name, '') ILIKE %s)", [like, like]
    rows = conn.execute(f"SELECT id, github_login, name, discord_user_id FROM users {where} "
                        "ORDER BY lower(github_login), id LIMIT %s", [*params, limit]).fetchall()
    return {"items": rows}


# --- Discord ---------------------------------------------------------------

def _bot(request: Request) -> Discord:
    """O cliente do bot. O httpx.Client fica em app.state (os testes trocam por um httpx.MockTransport)."""
    state = request.app.state
    if getattr(state, "discord_http", None) is None:
        state.discord_http = httpx.Client(timeout=TIMEOUT)
    return Discord(state.settings.discord_bot_token, state.discord_http)


def _guild_error(e: Exception) -> str:
    if isinstance(e, DiscordError) and e.status == 401:
        return "O Discord recusou o token do bot (HUB_DISCORD_BOT_TOKEN)."
    if isinstance(e, DiscordError) and e.status in (403, 404):
        return ("O bot não está no servidor HUB_DISCORD_GUILD_ID ou não enxerga ele: confira o ID do servidor e "
                f"se o bot foi convidado ({e}).")
    if isinstance(e, RateLimited):
        return "O Discord pediu para esperar um pouco (limite de requisições). Tente de novo em alguns segundos."
    if isinstance(e, httpx.HTTPError):
        return f"Não deu para falar com o Discord: {type(e).__name__}."
    return f"O Discord recusou: {e}"


def _guild(bot: Discord, guild_id: str) -> dict[str, list[dict[str, Any]]]:
    channels = bot.guild_channels(guild_id)
    categories = {c["id"]: c for c in channels if c.get("type") == CATEGORY}

    def order(c: dict) -> tuple:  # como na barra do Discord: sem categoria primeiro, depois cada categoria
        cat = categories.get(c.get("parent_id") or "")
        return (cat is not None, cat.get("position", 0) if cat else 0, int(cat["id"]) if cat else 0,
                c.get("position", 0), int(c["id"]))

    texts = sorted((c for c in channels if c.get("type") in TEXT_CHANNELS), key=order)
    roles = sorted((r for r in bot.guild_roles(guild_id)
                    if r["id"] != guild_id and r.get("name") != "@everyone" and not r.get("managed")),
                   key=lambda r: (-r.get("position", 0), int(r["id"])))
    emojis = sorted((e for e in bot.guild_emojis(guild_id) if e.get("id") and e.get("available", True)),
                    key=lambda e: (e.get("name") or "").lower())
    return {
        "channels": [{"id": c["id"], "name": c.get("name") or "",
                      "parent": (categories.get(c.get("parent_id") or "") or {}).get("name")} for c in texts],
        "roles": [{"id": r["id"], "name": r.get("name") or "", "color": r.get("color") or 0} for r in roles],
        "emojis": [{"id": e["id"], "name": e.get("name") or "", "animated": bool(e.get("animated"))} for e in emojis],
    }


@router.get("/discord")
def discord_guild(request: Request, user=Depends(require_manager)):
    s = request.app.state.settings
    empty: dict[str, list] = {"channels": [], "roles": [], "emojis": []}
    if not (s.discord_bot_token and s.discord_guild_id):
        return {"configured": False, "error": None, **empty}
    key, now = (s.discord_bot_token, s.discord_guild_id), time.monotonic()
    cached = getattr(request.app.state, "discord_cache", None)
    if cached and cached[0] == key and now - cached[1] < CACHE_SECONDS:
        return cached[2]
    try:
        out = {"configured": True, "error": None, **_guild(_bot(request), s.discord_guild_id)}
    except (DiscordError, RateLimited, httpx.HTTPError) as e:
        return {"configured": True, "error": _guild_error(e), **empty}  # erro não fica no cache
    request.app.state.discord_cache = (key, now, out)
    return out


def _send_error(e: Exception, kind: str) -> str:
    if isinstance(e, DmBlocked):
        return ("O Discord não deixou o bot mandar DM para você: libere as mensagens diretas de membros do servidor "
                "nas configurações de privacidade.")
    if isinstance(e, RateLimited):
        return f"O Discord pediu para esperar {e.retry_after:.0f} s (limite de requisições). Tente de novo depois."
    if isinstance(e, DiscordError) and e.status in (403, 404) and kind == "channel":
        return f"O bot não enxerga o canal ou não pode mandar mensagem nele (View Channels e Send Messages): {e}"
    if isinstance(e, httpx.HTTPError):
        return f"Não deu para falar com o Discord: {type(e).__name__}."
    return f"O Discord recusou a mensagem de teste: {e}"


@router.post("/test")
def send_test(body: SendTest, request: Request, user=Depends(require_manager),
              conn: Connection = Depends(get_conn, scope="function")):
    s = request.app.state.settings
    _check_people(conn, body.rule)
    if not s.discord_bot_token:
        raise HTTPException(503, "O bot do Discord não está configurado neste hub (HUB_DISCORD_BOT_TOKEN).")
    rule = body.rule.model_dump()
    # Só a entrega pedida: o canal da regra ou a DM de quem pediu o teste (as DMs da regra não recebem o teste).
    rule.update(dm_requester=False, dm_actor=False, user_ids=[])
    if body.target == "channel":
        if not rule["channel_id"]:
            raise HTTPException(409, "A regra não tem canal: escolha um canal ou mande o teste para você.")
        to = rule["channel_id"]
    else:
        if user.get("impersonated_by"):
            raise HTTPException(409, "Volte a ser você mesmo para receber o teste (você está usando o hub como outra "
                                     "pessoa).")
        me = conn.execute("SELECT discord_user_id FROM users WHERE id = %s", (user["id"],)).fetchone()
        if not me["discord_user_id"]:
            raise HTTPException(409, "Vincule a sua conta do Discord (página Integrações) para receber o teste por DM.")
        to = me["discord_user_id"]
        rule.update(channel_id=None, user_ids=[user["id"]])  # a DM sai sem notificar ninguém (NO_MENTIONS)
    ev = engine.event(rule["event"])
    [delivery] = engine.deliveries(conn, rule, ev, engine.sample_context(ev), s.public_url, datetime.now(timezone.utc),
                                   items=engine.sample_items(ev, s.public_url), test=True)
    bot = _bot(request)
    try:
        if delivery["kind"] == "channel":
            bot.send(to, delivery["message"])
        else:
            bot.send_dm(to, delivery["message"])
    except (DiscordError, DmBlocked, RateLimited, httpx.HTTPError) as e:
        raise HTTPException(502, _send_error(e, delivery["kind"]))
    return {"sent": [{"kind": delivery["kind"], "to": to}]}
