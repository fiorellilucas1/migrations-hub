"""Alertas do Discord (regras configuráveis): horas úteis, eventos → entregas, envio com o Discord simulado, lembretes
da Fila do DBA, adoção do .env e vínculo da conta. Nunca fala com o Discord de verdade (httpx.MockTransport)."""
import dataclasses
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app import discord_oauth
from app.alerts import emit, engine
from app.alerts.catalog import Context
from app.alerts.render import COMPONENTS_V2, CONTAINER, ROW, SECTION, TEXT
from app.db import CONN_OPTIONS
from app.notifier.business_hours import BusinessHours
from app.notifier.discord_api import Discord
from app.notifier.run import NotifierConfig, adopt_env, fan_out, remind, send_one, stale_items
from tests.test_api import API, client_as, user_id
from tests.test_review import client, ready, sql  # noqa: F401 (client é fixture)

SP = ZoneInfo("America/Sao_Paulo")
HOURS = BusinessHours.parse("09:00-18:00", "1-5", "America/Sao_Paulo")


def sp(*args):
    return datetime(*args, tzinfo=SP)


# --- horas úteis -----------------------------------------------------------

def test_horas_uteis_no_mesmo_dia():
    assert HOURS.between(sp(2026, 12, 7, 10), sp(2026, 12, 7, 16)) == 6  # segunda


def test_horas_uteis_atravessam_a_noite_e_o_fim_de_semana():
    assert HOURS.between(sp(2026, 12, 7, 17), sp(2026, 12, 8, 14)) == 6       # seg 17h → ter 14h
    assert HOURS.between(sp(2026, 12, 11, 16), sp(2026, 12, 14, 13)) == 6     # sex 16h → seg 13h
    assert HOURS.between(sp(2026, 12, 12, 10), sp(2026, 12, 13, 20)) == 0     # sábado e domingo


def test_horas_uteis_com_fuso_e_fora_do_expediente():
    utc = datetime(2026, 12, 7, 15, tzinfo=timezone.utc)                       # 12h em São Paulo
    assert HOURS.between(sp(2026, 12, 7, 7), utc) == 3
    assert HOURS.is_open(utc) and not HOURS.is_open(sp(2026, 12, 7, 18, 30)) and not HOURS.is_open(sp(2026, 12, 12, 10))
    assert HOURS.between(utc, sp(2026, 12, 7, 7)) == 0


@pytest.mark.parametrize("hours, days", [("18:00-09:00", "1-5"), ("9h-18h", "1-5"), ("09:00-18:00", "0-8")])
def test_horario_util_invalido(hours, days):
    with pytest.raises(ValueError):
        BusinessHours.parse(hours, days)


def test_quem_deve_lembrete():
    now = sp(2026, 12, 8, 15)  # terça 15h
    rows = [
        {"id": 1, "title": "Velha", "awaiting_dba_since": sp(2026, 12, 7, 9), "reminded_at": None},             # 15 h
        {"id": 2, "title": "Nova", "awaiting_dba_since": sp(2026, 12, 8, 11), "reminded_at": None},             # 4 h
        {"id": 3, "title": "Lembrada", "awaiting_dba_since": sp(2026, 12, 7, 9), "reminded_at": sp(2026, 12, 8, 13)},
    ]
    items, due = stale_items(rows, HOURS, 6, now)
    assert [i["id"] for i in items] == [1, 3] and due
    rows[0]["reminded_at"] = sp(2026, 12, 8, 14)
    assert stale_items(rows, HOURS, 6, now)[1] is False                       # as duas lembradas há pouco
    rows[0]["reminded_at"] = sp(2026, 12, 7, 8)                                # antes de entrar na fila: não conta
    assert stale_items(rows, HOURS, 6, now)[1] is True




# --- Discord simulado e fixtures -------------------------------------------

class FakeDiscord:
    """A API do Discord simulada: DM aberta no canal `dm-<id>`; `dm_reply` e `channel_reply` decidem a resposta do
    envio; `error` simula a rede caindo."""

    def __init__(self, dm_reply=(200, {"id": "m1"}), channel_reply=(200, {"id": "m2"}), error=None):
        self.dm_reply, self.channel_reply, self.error, self.sent = dm_reply, channel_reply, error, []
        self.client = Discord("token-de-teste", httpx.Client(transport=httpx.MockTransport(self.handle)))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.error:
            raise self.error
        body = json.loads(request.content)
        if request.url.path.endswith("/users/@me/channels"):
            return httpx.Response(200, json={"id": f"dm-{body['recipient_id']}"})
        channel = request.url.path.split("/")[-2]
        self.sent.append((channel, body))
        status, data = self.dm_reply if channel.startswith("dm-") else self.channel_reply
        return httpx.Response(status, json=data)


def cfg(**over):
    base = NotifierConfig(bot_token="t", channel_id="canal", role_id="777", public_url="https://hub.exemplo",
                          hours=HOURS, stale_hours=6, reminder_check_minutes=30, poll_seconds=1)
    return dataclasses.replace(base, **over)


CANAL, CARGO = "900000000000000001", "800000000000000001"

BASE_TEMPLATE = {"layout": "v2", "color": 5793266, "emoji": {"unicode": "ℹ️"}, "content": "",
                 "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "",
                 "description": "{{quem_pediu}} pediu e {{quem_fez}} fez.", "details": [], "thumbnail": "", "image": "",
                 "footer": {"text": "Hub de Migrations", "timestamp": True}, "item": "", "buttons": []}


@pytest.fixture()
def linked(client):
    """Ana (dev, sem can_merge) e Bia (dba, com can_merge) com o Discord vinculado, sem nenhuma regra ativa e nada
    pendente de outros testes. No fim, devolve as regras (e as semeadas) como estavam."""
    sql(client, "UPDATE notifications SET status = 'skipped' WHERE status = 'pending'")
    sql(client, "UPDATE alert_events SET processed_at = now() WHERE processed_at IS NULL")
    enabled = [r["id"] for r in sql(client, "SELECT id FROM alert_rules WHERE enabled")]
    seeds = sql(client, "SELECT * FROM alert_rules WHERE seed_key IS NOT NULL")
    last = sql(client, "SELECT coalesce(max(id), 0) AS n FROM alert_rules")[0]["n"]
    sql(client, "UPDATE alert_rules SET enabled = false")
    sql(client, "UPDATE users SET discord_user_id = '111', discord_username = 'ana' WHERE github_id = 1001")
    sql(client, "UPDATE users SET discord_user_id = '222', discord_username = 'bia' WHERE github_id = 1002")
    yield client
    sql(client, "DELETE FROM alert_rules WHERE seed_key IS NULL AND id > %s", (last,))
    for s in seeds:
        sql(client, """UPDATE alert_rules SET channel_id = %s, role_ids = %s, dm_requester = %s, conditions = %s,
                              params = %s, template = %s WHERE id = %s""",
            (s["channel_id"], s["role_ids"], s["dm_requester"], Jsonb(s["conditions"]), Jsonb(s["params"]),
             Jsonb(s["template"]), s["id"]))
    sql(client, "UPDATE alert_rules SET enabled = true WHERE id = ANY(%s)", (enabled,))
    sql(client, """UPDATE users SET discord_user_id = NULL, discord_username = NULL, discord_dm_blocked_warned_at = NULL
                   WHERE github_id IN (1001, 1002)""")
    sql(client, "UPDATE notifications SET status = 'skipped' WHERE status = 'pending'")
    sql(client, "UPDATE alert_events SET processed_at = now() WHERE processed_at IS NULL")
    sql(client, "UPDATE requests SET status = 'rejected', awaiting_dba_since = NULL WHERE id = ANY(%s)", (STALE,))
    STALE.clear()


def mk_rule(c, event, *, name="Regra de teste", enabled=True, conditions=None, channel_id=None, role_ids=(),
            user_ids=(), mention_user_ids=(), dm_requester=False, dm_actor=False, template=None, params=None):
    [r] = sql(c, """INSERT INTO alert_rules (name, event, enabled, conditions, channel_id, role_ids, user_ids,
                                             mention_user_ids, dm_requester, dm_actor, template, params)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              (name, event, enabled, Jsonb(conditions or {}), channel_id, list(role_ids), list(user_ids),
               list(mention_user_ids), dm_requester, dm_actor, Jsonb(template or BASE_TEMPLATE), Jsonb(params or {})))
    return r["id"]


def seed_on(c, *keys):
    sql(c, "UPDATE alert_rules SET enabled = true WHERE seed_key = ANY(%s)", (list(keys),))


def seed_id(c, key):
    return sql(c, "SELECT id FROM alert_rules WHERE seed_key = %s", (key,))[0]["id"]


def do_emit(c, event, **kw):
    with c.app.state.pool.connection() as conn:
        emit(conn, event, **kw)


def own_conn():
    """Conexão própria em autocommit, como a do hub-notifier (as do pool da API não são)."""
    return psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                           options=CONN_OPTIONS)


def fan(**over):
    with own_conn() as conn:
        while fan_out(conn, cfg(**over)):
            pass


def run_one(fake, **over):
    with own_conn() as conn:
        return send_one(conn, fake.client, cfg(**over))


def delivered(c, rule_id, request_id=None):
    """As entregas da regra (as das regras semeadas ficam entre os testes: filtre pela requisição)."""
    return sql(c, "SELECT * FROM notifications WHERE rule_id = %s AND (%s::bigint IS NULL OR request_id = %s) ORDER BY id",
               (rule_id, request_id, request_id))


def container(m: dict) -> dict:
    assert m["flags"] == COMPONENTS_V2
    return next(c for c in m["components"] if c["type"] == CONTAINER)


def texts(m: dict) -> list[str]:
    """Os textos do bloco (container) do layout novo, na ordem."""
    return [c["content"] for c in container(m)["components"] if c["type"] == TEXT]


def top(m: dict) -> list[str]:
    """Os textos soltos acima do bloco (o `content` do template: é onde as menções notificam)."""
    return [c["content"] for c in m["components"] if c["type"] == TEXT]


def row_buttons(m: dict) -> list[dict]:
    return next(c for c in m["components"] if c["type"] == ROW)["components"]


SEM_MENSAGEM = object()


def notif(c, *, kind="channel", recipient=None, channel=CANAL, message=None):
    """Uma entrega pendente, direto na fila (sem passar pelas regras). `message=SEM_MENSAGEM`: sem mensagem montada."""
    if message is None:
        message = {"content": "oi", "allowed_mentions": {"parse": []}}
    [r] = sql(c, """INSERT INTO notifications (event, kind, recipient_user_id, channel_id, message)
                    VALUES ('request.approved', %s, %s, %s, %s) RETURNING id""",
              (kind, recipient, channel if kind == "channel" else None,
               None if message is SEM_MENSAGEM else Jsonb(message)))
    return r["id"]


def one(c, nid):
    return sql(c, "SELECT * FROM notifications WHERE id = %s", (nid,))[0]


# --- as 6 regras semeadas: a mesma DM de antes -------------------------------

SEEDED = [
    ("request.awaiting_dba", {}, 5793266, "ℹ️",
     "Os testes passaram e sua requisição entrou na **Fila do DBA**. Agora é aguardar a aprovação.",
     "**Escopo** `whitelabel` · **Testes** passaram", "Abrir requisição", "/requests/{id}"),
    ("request.rejected_auto", {"reason": "vendas/dev: ERROR x"}, 15548997, "❌",
     "O teste automático reprovou sua requisição antes de ela chegar ao DBA.",
     "**Motivo**\n```\nvendas/dev: ERROR x\n```", "Corrigir requisição", "/requests/{id}/edit"),
    ("request.approved", {"reason": "ok", "release": "WL 2"}, 2336090, "✅", "Sua requisição foi **aprovada** e entrou na versão WL 2.",
     "**Aprovada por** <@222> · **Escopo** `whitelabel`", "Abrir requisição", "/requests/{id}"),
    ("request.rejected_dba", {"reason": "Use NOT VALID"}, 15548997, "❌", "<@222> reprovou sua requisição.",
     "**Motivo**\n> Use NOT VALID", "Corrigir requisição", "/requests/{id}/edit"),
    ("request.generation_failed", {"error": "a coluna ```x``` já existe"}, 15548997, "❌",
     "Não deu pra gerar a migration a partir do seu pedido.",
     "**Erro**\n```\na coluna '''x''' já existe\n```", "Corrigir requisição", "/requests/{id}/edit"),
    ("request.merged", {"version": 3, "release": "WL 2"}, 5793266, "ℹ️",
     "<@222> fez o merge da sua requisição. Ela já pode ir para o deploy.", "**Versão** WL 2", "Abrir requisição",
     "/requests/{id}"),
]


@pytest.mark.parametrize("event, payload, color, emoji, description, detail, button, path", SEEDED,
                         ids=[s[0] for s in SEEDED])
def test_regra_semeada_gera_a_mesma_dm_de_antes(linked, event, payload, color, emoji, description, detail, button, path):
    seed_on(linked, event)
    req, _ = ready(linked)
    do_emit(linked, event, request_id=req, actor_id=user_id(linked, 1002), **payload)
    fan()
    [n] = delivered(linked, seed_id(linked, event), req)
    assert (n["kind"], n["status"], n["recipient_user_id"], n["request_id"]) == ("dm", "pending", user_id(linked, 1001), req)
    m = n["message"]
    assert container(m)["accent_color"] == color
    head, body, foot = texts(m)
    assert head == f"### {emoji} [#{req} · Adicionar email](https://hub.exemplo/requests/{req})\n{description}"
    assert body == detail
    assert foot.startswith("-# Hub de Migrations · <t:") and ":d> às <t:" in foot
    [b] = row_buttons(m)
    assert (b["label"], b["url"], b["style"]) == (button, f"https://hub.exemplo{path.format(id=req)}", 5)
    assert m["allowed_mentions"] == {"parse": []}  # a DM não notifica ninguém além de quem recebe


def test_merge_so_avisa_quem_pediu_sem_can_merge(linked):
    seed_on(linked, "request.merged")
    ana, _ = ready(linked)
    bia, _ = ready(linked, requester=1002)
    for req in (ana, bia):
        do_emit(linked, "request.merged", request_id=req, actor_id=user_id(linked, 1002), version=3, release="WL 2")
    fan()
    assert delivered(linked, seed_id(linked, "request.merged"), bia) == []
    [n] = delivered(linked, seed_id(linked, "request.merged"), ana)
    assert n["recipient_user_id"] == user_id(linked, 1001)


def test_sem_url_publica_nao_ha_link_nem_botao(linked):
    seed_on(linked, "request.approved")
    req, _ = ready(linked)
    do_emit(linked, "request.approved", request_id=req, actor_id=user_id(linked, 1002))
    fan(public_url="")
    [n] = delivered(linked, seed_id(linked, "request.approved"), req)
    assert "](" not in texts(n["message"])[0] and len(n["message"]["components"]) == 1


# --- emit ------------------------------------------------------------------

def events(c, req):
    return sql(c, "SELECT * FROM alert_events WHERE request_id = %s ORDER BY id", (req,))


def test_emit_so_grava_com_regra_ativa(linked):
    req, _ = ready(linked)
    do_emit(linked, "request.approved", request_id=req)
    assert events(linked, req) == []                              # sem regra ativa, ninguém lê o evento
    rule = mk_rule(linked, "request.approved", enabled=False, dm_requester=True)
    do_emit(linked, "request.approved", request_id=req)
    assert events(linked, req) == []                              # regra desligada não conta
    sql(linked, "UPDATE alert_rules SET enabled = true WHERE id = %s", (rule,))
    do_emit(linked, "request.rejected_dba", request_id=req)
    assert events(linked, req) == []                              # regra de outro evento não conta
    do_emit(linked, "request.approved", request_id=req, actor_id=user_id(linked, 1002), reason="ok")
    [ev] = events(linked, req)
    assert (ev["event"], ev["actor_user_id"], ev["payload"], ev["processed_at"]) == (
        "request.approved", user_id(linked, 1002), {"reason": "ok"}, None)


def test_emit_recusa_evento_fora_do_catalogo(linked):
    with pytest.raises(ValueError, match="evento desconhecido"):
        do_emit(linked, "request.inventado")


def test_evento_sem_regra_que_combine_vira_processado_sem_entrega(linked):
    req, _ = ready(linked)
    rule = mk_rule(linked, "request.approved", dm_requester=True, conditions={"scopes": ["clientea"]})
    do_emit(linked, "request.approved", request_id=req)
    fan()
    assert delivered(linked, rule) == []
    assert events(linked, req)[0]["processed_at"] is not None


# --- fan_out: canal, DMs, menções ------------------------------------------

def test_regra_de_canal_marca_cargos_e_pessoas_e_a_dm_nao_marca_ninguem(linked):
    ana, bia = user_id(linked, 1001), user_id(linked, 1002)
    template = {**BASE_TEMPLATE, "content": "{{cargos}} {{pessoas}}"}
    rule = mk_rule(linked, "request.approved", channel_id=CANAL, role_ids=[CARGO], mention_user_ids=[bia],
                   dm_requester=True, dm_actor=True, template=template)
    req, _ = ready(linked)
    do_emit(linked, "request.approved", request_id=req, actor_id=bia)
    fan()
    channel, *dms = delivered(linked, rule)
    assert (channel["kind"], channel["channel_id"], channel["recipient_user_id"]) == ("channel", CANAL, None)
    assert top(channel["message"]) == [f"<@&{CARGO}> <@222>"]
    assert channel["message"]["allowed_mentions"] == {"parse": [], "roles": [CARGO], "users": ["111", "222"]}
    assert sorted((d["kind"], d["recipient_user_id"]) for d in dms) == sorted([("dm", ana), ("dm", bia)])
    assert all(d["message"]["allowed_mentions"] == {"parse": []} for d in dms)
    assert {d["request_id"] for d in [channel, *dms]} == {req}


def test_mencao_escrita_no_titulo_nao_notifica_ninguem(linked):
    rule = mk_rule(linked, "request.approved", channel_id=CANAL, role_ids=[CARGO])
    req, _ = ready(linked)
    sql(linked, "UPDATE requests SET title = '@everyone <@999> <@&555>' WHERE id = %s", (req,))
    do_emit(linked, "request.approved", request_id=req, actor_id=user_id(linked, 1002))
    fan()
    [n] = delivered(linked, rule)
    assert n["message"]["allowed_mentions"] == {"parse": [], "roles": [CARGO], "users": ["111", "222"]}
    assert "@everyone <@999> <@&555>" in texts(n["message"])[0]   # aparece como texto, mas não notifica ninguém


def test_pessoas_da_regra_recebem_dm_e_so_as_ativas_sao_marcadas(linked):
    bia = user_id(linked, 1002)
    sql(linked, """INSERT INTO users (github_id, github_login, name, role, is_active)
                   VALUES (9101, 'dev-sem-discord', 'Sem Discord', 'dev', true),
                          (9102, 'dev-inativo', 'Inativo', 'dev', false) ON CONFLICT (github_id) DO NOTHING""")
    sem, inativo = user_id(linked, 9101), user_id(linked, 9102)
    sql(linked, "UPDATE users SET discord_user_id = '333' WHERE id = %s", (inativo,))
    try:
        rule = mk_rule(linked, "request.approved", channel_id=CANAL, user_ids=[bia, bia],
                       mention_user_ids=[bia, sem, inativo], template={**BASE_TEMPLATE, "content": "{{pessoas}}"})
        req, _ = ready(linked)
        do_emit(linked, "request.approved", request_id=req)
        fan()
        channel, dm = delivered(linked, rule)
        assert top(channel["message"]) == ["<@222> **dev-sem-discord**"]   # sem vínculo: o login; inativo: fora
        assert (dm["kind"], dm["recipient_user_id"]) == ("dm", bia)        # repetido na regra, uma DM só
    finally:
        sql(linked, "DELETE FROM users WHERE github_id IN (9101, 9102)")


# --- condições (filtros) ---------------------------------------------------

ANA = {"id": 1, "can_merge": False}
BIA = {"id": 2, "can_merge": True}


@pytest.mark.parametrize("conditions, ctx, expected", [
    ({}, Context({}, {}), True),
    ({"scopes": ["vendas"]}, Context({}, {}, facts={"scope": "vendas"}), True),
    ({"scopes": ["vendas"]}, Context({}, {}, facts={"scope": "rh"}), False),
    ({"environments": ["prod"]}, Context({}, {}, facts={"environment": "prod"}), True),
    ({"environments": ["prod", "stg"]}, Context({}, {}, facts={"environment": "dev"}), False),
    ({"kinds": ["rollback"]}, Context({}, {}, facts={"kind": "apply"}), False),
    ({"kinds": ["rollback"]}, Context({}, {}, facts={"kind": "rollback"}), True),
    ({"colors": ["red"]}, Context({}, {}, facts={"color": "yellow"}), False),
    ({"colors": ["red", "yellow"]}, Context({}, {}, facts={"color": "yellow"}), True),
    ({"skip_self": True}, Context({}, {}, requester=ANA, actor=ANA), False),
    ({"skip_self": True}, Context({}, {}, requester=ANA, actor=BIA), True),
    ({"skip_self": True}, Context({}, {}, requester=ANA, actor=None), True),
    ({"requester_without_merge": True}, Context({}, {}, requester=ANA), True),
    ({"requester_without_merge": True}, Context({}, {}, requester=BIA), False),
    ({"scopes": ["vendas"], "skip_self": True}, Context({}, {}, requester=ANA, actor=BIA, facts={"scope": "rh"}), False),
])
def test_condicoes_da_regra(conditions, ctx, expected):
    assert engine.matches({"conditions": conditions}, ctx) is expected


def test_filtro_de_escopo_e_skip_self_no_fan_out(linked):
    ana, bia = user_id(linked, 1001), user_id(linked, 1002)
    scoped = mk_rule(linked, "request.approved", dm_requester=True, conditions={"scopes": ["whitelabel"]})
    other = mk_rule(linked, "request.approved", dm_requester=True, conditions={"scopes": ["clientea"]})
    self_ = mk_rule(linked, "request.approved", user_ids=[bia], conditions={"skip_self": True})
    req, _ = ready(linked)
    do_emit(linked, "request.approved", request_id=req, actor_id=bia)
    do_emit(linked, "request.approved", request_id=req, actor_id=ana)   # Ana aprovando o próprio pedido
    fan()
    assert len(delivered(linked, scoped)) == 2 and delivered(linked, other) == []
    assert len(delivered(linked, self_)) == 1                           # quem fez = quem pediu fica de fora


def test_regra_com_template_quebrado_nao_trava_as_outras_nem_o_evento(linked):
    quebrada = mk_rule(linked, "request.approved", dm_requester=True,
                       template={**BASE_TEMPLATE, "buttons": [{"link": "requisicao"}]})   # botão sem rótulo
    boa = mk_rule(linked, "request.approved", dm_requester=True)
    req, _ = ready(linked)
    do_emit(linked, "request.approved", request_id=req)
    fan()
    assert delivered(linked, quebrada) == [] and len(delivered(linked, boa)) == 1
    assert events(linked, req)[0]["processed_at"] is not None


# --- envio -----------------------------------------------------------------

def test_envio_no_canal_e_na_dm(linked):
    c1 = notif(linked)
    d1 = notif(linked, kind="dm", recipient=user_id(linked, 1001), message={"content": "dm"})
    fake = FakeDiscord()
    assert run_one(fake) and run_one(fake)
    assert run_one(fake) is False                                  # nada mais pendente
    assert fake.sent == [(CANAL, {"content": "oi", "allowed_mentions": {"parse": []}}),
                         ("dm-111", {"content": "dm"})]
    assert one(linked, c1)["status"] == one(linked, d1)["status"] == "sent"
    assert one(linked, c1)["sent_at"] is not None


def test_dm_sem_discord_vinculado_e_entrega_sem_mensagem_sao_puladas(linked):
    sql(linked, "UPDATE users SET discord_user_id = NULL WHERE github_id = 1001")
    sem_vinculo = notif(linked, kind="dm", recipient=user_id(linked, 1001))
    sem_mensagem = notif(linked, kind="dm", recipient=user_id(linked, 1002), message=SEM_MENSAGEM)
    fake = FakeDiscord()
    run_one(fake)
    run_one(fake)
    assert fake.sent == []
    assert [one(linked, n)["status"] for n in (sem_vinculo, sem_mensagem)] == ["skipped", "skipped"]


def test_dm_fechada_avisa_no_canal_sem_o_conteudo_uma_vez_por_dia(linked):
    a = notif(linked, kind="dm", recipient=user_id(linked, 1001), message={"content": "segredo do titulo"})
    b = notif(linked, kind="dm", recipient=user_id(linked, 1001), message={"content": "segredo do motivo"})
    fake = FakeDiscord(dm_reply=(403, {"code": 50007, "message": "Cannot send messages to this user"}))
    run_one(fake)
    run_one(fake)
    in_channel = [body for channel, body in fake.sent if channel == "canal"]
    assert len(in_channel) == 1                                     # o segundo bloqueio no mesmo dia não avisa de novo
    assert in_channel[0]["content"].startswith("<@111> tentei te mandar uma mensagem")
    assert "segredo" not in json.dumps(in_channel[0])
    assert in_channel[0]["allowed_mentions"] == {"parse": [], "users": ["111"]}
    assert [one(linked, n)["status"] for n in (a, b)] == ["skipped", "skipped"]
    # No dia seguinte, avisa de novo.
    sql(linked, "UPDATE users SET discord_dm_blocked_warned_at = now() - interval '25 hours' WHERE github_id = 1001")
    notif(linked, kind="dm", recipient=user_id(linked, 1001))
    run_one(fake)
    assert len([1 for channel, _ in fake.sent if channel == "canal"]) == 2


def test_dm_fechada_sem_canal_do_sistema_nao_avisa(linked):
    nid = notif(linked, kind="dm", recipient=user_id(linked, 1001))
    fake = FakeDiscord(dm_reply=(403, {"code": 50007, "message": "x"}))
    run_one(fake, channel_id="")
    assert [c for c, _ in fake.sent if c == "canal"] == [] and one(linked, nid)["status"] == "skipped"


def test_erro_4xx_do_discord_e_falha_sem_tentar_de_novo(linked):
    nid = notif(linked)
    fake = FakeDiscord(channel_reply=(404, {"code": 10003, "message": "Unknown Channel"}))
    assert run_one(fake) is True
    n = one(linked, nid)
    assert (n["status"], n["attempts"]) == ("failed", 0) and "404" in n["last_error"] and "Unknown Channel" in n["last_error"]
    assert run_one(fake) is False and len(fake.sent) == 1


def test_limite_do_discord_e_erro_tentam_de_novo(linked):
    nid = notif(linked, kind="dm", recipient=user_id(linked, 1001))
    run_one(FakeDiscord(dm_reply=(429, {"retry_after": 120})))
    n = one(linked, nid)
    assert n["status"] == "pending" and n["attempts"] == 0 and n["next_attempt_at"] > n["created_at"] + timedelta(seconds=100)
    sql(linked, "UPDATE notifications SET next_attempt_at = now() WHERE id = %s", (nid,))
    run_one(FakeDiscord(dm_reply=(500, {"message": "fora do ar"})))
    n = one(linked, nid)
    assert n["status"] == "pending" and n["attempts"] == 1 and "500" in n["last_error"]
    assert n["next_attempt_at"] > n["created_at"] + timedelta(seconds=30)


def test_rede_fora_do_ar_tenta_de_novo_e_depois_desiste(linked):
    nid = notif(linked)
    run_one(FakeDiscord(error=httpx.ConnectError("sem rede")))
    n = one(linked, nid)
    assert (n["status"], n["attempts"]) == ("pending", 1) and "ConnectError" in n["last_error"]
    sql(linked, "UPDATE notifications SET attempts = 7, next_attempt_at = now() WHERE id = %s", (nid,))
    run_one(FakeDiscord(error=httpx.ConnectError("sem rede")))
    n = one(linked, nid)
    assert (n["status"], n["attempts"]) == ("failed", 8)


# --- lembrete da Fila do DBA -----------------------------------------------

def tuesday():
    """A próxima terça, 15h em São Paulo: dentro do expediente."""
    t = datetime.now(SP).replace(hour=15)
    return t + timedelta(days=(1 - t.weekday()) % 7 or 7)


STALE: list[int] = []   # as requisições paradas dos testes saem da Fila do DBA no fim (a fixture `linked` limpa)


def stale_request(c, scope="whitelabel", days=60):
    req, _ = ready(c)
    STALE.append(req)
    sql(c, "UPDATE requests SET awaiting_dba_since = now() - make_interval(days => %s), scope = %s WHERE id = %s",
        (days, scope, req))
    return req


def test_lembrete_da_fila_parada(linked):
    old = stale_request(linked, days=20000)    # a mais antiga da fila: entra entre os 10 primeiros da lista
    template = {**BASE_TEMPLATE, "title": "Fila do DBA", "title_link": "",
                "description": "{{cargos}} {{quantidade_texto}} na Fila do DBA há mais de {{horas}} h úteis",
                "item": "`#{{requisicao.id}}` {{requisicao.titulo}}\n-# parada há {{horas_parada}} h úteis",
                "buttons": [{"label": "Abrir Fila do DBA", "link": "fila", "url": "", "emoji": None}]}
    rule = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, role_ids=["777"], params={"stale_hours": 6},
                   template=template)
    day = tuesday()
    with own_conn() as conn:
        assert remind(conn, cfg(), day) is True
        assert remind(conn, cfg(), day + timedelta(hours=1)) is False   # já lembrada
        assert remind(conn, cfg(), day.replace(hour=20)) is False       # fora do expediente
    [n] = delivered(linked, rule)
    assert (n["kind"], n["channel_id"], n["event"]) == ("channel", CANAL, "queue.dba_stale")
    m = n["message"]
    head = texts(m)[0]
    assert head.startswith("### ℹ️ Fila do DBA\n<@&777> ") and head.endswith(" na Fila do DBA há mais de 6 h úteis")
    assert m["allowed_mentions"] == {"parse": [], "roles": ["777"], "users": []}
    mine = next(s for s in container(m)["components"] if s["type"] == SECTION and f"`#{old}`" in s["components"][0]["content"])
    assert mine["accessory"]["url"] == f"https://hub.exemplo/requests/{old}"
    assert "-# parada há " in mine["components"][0]["content"]
    assert row_buttons(m)[0]["url"] == "https://hub.exemplo/review"


def test_lembrete_adia_por_regra(linked):
    stale_request(linked)
    curta = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, params={"stale_hours": 6})
    longa = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, params={"stale_hours": 40})
    nunca = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, params={"stale_hours": 10_000_000})
    day = tuesday()
    with own_conn() as conn:
        assert remind(conn, cfg(), day) is True
        assert [len(delivered(linked, r)) for r in (curta, longa, nunca)] == [1, 1, 0]
        # Terça 15h → quarta 13h: 7 h úteis depois. A de 6 h volta; a de 40 h ainda não.
        assert remind(conn, cfg(), day + timedelta(hours=22)) is True
    assert [len(delivered(linked, r)) for r in (curta, longa, nunca)] == [2, 1, 0]


def test_lembrete_com_filtro_de_escopo_ignora_as_paradas_de_outros_escopos(linked):
    stale_request(linked, scope="whitelabel")
    rule = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, conditions={"scopes": ["whitelabel"]},
                   params={"stale_hours": 6})
    sem_escopo = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, conditions={"scopes": ["escopo-inexistente"]})
    day = tuesday()
    with own_conn() as conn:
        assert remind(conn, cfg(), day) is True
        assert delivered(linked, sem_escopo) == []
        stale_request(linked, scope="clientea")         # outra requisição parada, de outro escopo
        assert remind(conn, cfg(), day + timedelta(hours=1)) is False   # nada devido no escopo da regra
    assert len(delivered(linked, rule)) == 1


def test_lembrete_de_regra_desligada_nao_grava(linked):
    rule = mk_rule(linked, "queue.dba_stale", channel_id=CANAL, enabled=False)
    stale_request(linked)
    with own_conn() as conn:
        assert remind(conn, cfg(), tuesday()) is False
    assert delivered(linked, rule) == []


# --- adoção do .env pelo lembrete semeado ----------------------------------

def seed_rule(c):
    return sql(c, "SELECT * FROM alert_rules WHERE seed_key = 'queue.dba_stale'")[0]


def test_adocao_do_env_copia_canal_cargo_e_horas_uma_vez(linked):
    with own_conn() as conn:
        adopt_env(conn, cfg(channel_id=CANAL, role_id=CARGO, stale_hours=12))
        r = seed_rule(linked)
        assert (r["channel_id"], r["role_ids"], r["dm_requester"]) == (CANAL, [CARGO], False)
        assert r["params"] == {"stale_hours": 12, "adopted_env": True}
        # Depois de adotado, o que o gestor mudar na regra vale: o .env não sobrescreve de novo.
        sql(linked, "UPDATE alert_rules SET channel_id = NULL, params = params || '{\"stale_hours\": 8}' WHERE id = %s",
            (r["id"],))
        adopt_env(conn, cfg(channel_id="900000000000000002", role_id="", stale_hours=3))
    r = seed_rule(linked)
    assert r["channel_id"] is None and r["params"]["stale_hours"] == 8


def test_adocao_do_env_com_6_horas_nao_mexe_nas_horas_da_regra(linked):
    sql(linked, "UPDATE alert_rules SET params = '{\"stale_hours\": 9}' WHERE seed_key = 'queue.dba_stale'")
    with own_conn() as conn:
        adopt_env(conn, cfg(channel_id=CANAL, role_id="", stale_hours=6))
    r = seed_rule(linked)
    assert r["channel_id"] == CANAL and r["role_ids"] == [] and r["params"] == {"stale_hours": 9, "adopted_env": True}


def test_adocao_do_env_sem_canal_nao_faz_nada(linked):
    before = seed_rule(linked)
    with own_conn() as conn:
        adopt_env(conn, cfg(channel_id="", role_id=CARGO, stale_hours=12))
        adopt_env(conn, cfg(channel_id="canal", role_id=CARGO, stale_hours=12))   # canal que não é número
    assert seed_rule(linked) == before


# --- layout antigo (embed) -------------------------------------------------

def test_regra_no_layout_embed(linked):
    template = {**BASE_TEMPLATE, "layout": "embed", "author": "Hub", "content": "{{cargos}}",
                "details": [{"kind": "field", "name": "Escopo", "value": "{{escopo}}", "inline": True}],
                "buttons": [{"label": "Abrir", "link": "requisicao", "url": "", "emoji": None}]}
    rule = mk_rule(linked, "request.approved", channel_id=CANAL, role_ids=[CARGO], template=template)
    req, _ = ready(linked)
    do_emit(linked, "request.approved", request_id=req, actor_id=user_id(linked, 1002))
    fan()
    [n] = delivered(linked, rule)
    m = n["message"]
    assert "flags" not in m and m["content"] == f"<@&{CARGO}>"
    [embed] = m["embeds"]
    assert embed["title"] == f"ℹ️ #{req} · Adicionar email" and embed["url"] == f"https://hub.exemplo/requests/{req}"
    assert embed["author"] == {"name": "Hub"} and embed["color"] == 5793266
    assert embed["fields"] == [{"name": "Escopo", "value": "whitelabel", "inline": True}]
    assert embed["footer"] == {"text": "Hub de Migrations"} and "timestamp" in embed
    assert m["components"][0]["components"][0]["url"] == f"https://hub.exemplo/requests/{req}"
    fake = FakeDiscord()
    run_one(fake)                                                  # o canal recebe o JSON como está
    assert fake.sent == [(CANAL, m)]


# --- vínculo da conta ------------------------------------------------------

@pytest.fixture()
def discord_on(client, monkeypatch):
    s = client.app.state.settings
    client.app.state.settings = dataclasses.replace(
        s, discord_client_id="cid", discord_client_secret="sec", discord_redirect_uri="http://t/api/v1/me/discord/callback")
    monkeypatch.setattr(discord_oauth, "exchange_code", lambda *a: "tok")
    monkeypatch.setattr(discord_oauth, "get_user", lambda tok: {"id": "555", "username": "ana.souza"})
    yield client
    client.app.state.settings = s
    sql(client, "UPDATE users SET discord_user_id = NULL, discord_username = NULL, discord_linked_at = NULL "
                "WHERE discord_user_id IN ('555')")


def test_discord_desligado(client):
    ana = client_as(client, 1001)
    assert ana.get(f"{API}/me/discord").json()["configured"] is False
    assert ana.get(f"{API}/me/discord/link", follow_redirects=False).status_code == 404


def test_vincular_e_desvincular(discord_on):
    ana = client_as(discord_on, 1001)
    r = ana.get(f"{API}/me/discord/link", follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("https://discord.com/oauth2/authorize?")
    state = r.cookies["hub_discord_state"]
    back = discord_on.get(f"{API}/me/discord/callback", params={"code": "c", "state": state},
                          cookies={"hub_discord_state": state}, follow_redirects=False)
    assert back.headers["location"].endswith("/integrar?discord=ok")
    assert ana.get(f"{API}/me/discord").json() | {"linked_at": None} == {
        "configured": True, "linked": True, "username": "ana.souza", "linked_at": None}
    # A mesma conta do Discord não vincula em outra pessoa.
    bia = client_as(discord_on, 1002)
    state_bia = bia.get(f"{API}/me/discord/link", follow_redirects=False).cookies["hub_discord_state"]
    other = discord_on.get(f"{API}/me/discord/callback", params={"code": "c", "state": state_bia},
                           cookies={"hub_discord_state": state_bia}, follow_redirects=False)
    assert other.headers["location"].endswith("/integrar?discord=em_uso")
    assert ana.delete(f"{API}/me/discord").status_code == 204
    assert ana.get(f"{API}/me/discord").json()["linked"] is False


def test_callback_sem_state_valido_ou_cancelado(discord_on):
    r = discord_on.get(f"{API}/me/discord/callback", params={"code": "c", "state": "1.9999999999.x.forjado"},
                       cookies={"hub_discord_state": "1.9999999999.x.forjado"}, follow_redirects=False)
    assert r.headers["location"].endswith("/integrar?discord=state")
    r = discord_on.get(f"{API}/me/discord/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert r.headers["location"].endswith("/integrar?discord=cancelado")
