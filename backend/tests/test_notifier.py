"""Avisos no Discord: horas úteis, mensagens, vínculo da conta, outbox e o envio com o Discord simulado."""
import dataclasses
import json
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import psycopg
import pytest
from psycopg.rows import dict_row

from app import discord_oauth, notify
from app.notifier import messages
from app.notifier.business_hours import BusinessHours
from app.notifier.discord_api import Discord
from app.notifier.run import NotifierConfig, remind, send_one, stale_items
from tests.test_api import API, client_as, user_id
from tests.test_review import client, decide, ready, sql  # noqa: F401 (client é fixture)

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


# --- mensagens -------------------------------------------------------------

REQ = {"id": 128, "title": "Adicionar coluna status em pedidos", "scope": "whitelabel"}
NOW = datetime(2026, 12, 8, 15, tzinfo=timezone.utc)


def test_mensagem_de_reprovacao_do_dba():
    m = messages.dm("rejected_dba", REQ, {"reason": "Use NOT VALID"}, {"github_login": "dba-bia", "discord_user_id": "9"},
                    "https://hub.exemplo", NOW)
    [e] = m["embeds"]
    assert e["title"] == "#128 · Adicionar coluna status em pedidos" and e["color"] == messages.RED
    assert e["description"] == "<@9> reprovou sua requisição." and e["fields"][0]["value"] == "> Use NOT VALID"
    [button] = m["components"][0]["components"]
    assert (button["label"], button["url"]) == ("Corrigir requisição", "https://hub.exemplo/requests/128/edit")
    assert m["allowed_mentions"] == {"parse": []}  # a DM não notifica ninguém além de quem recebe


def test_mensagens_de_cada_evento():
    for event in notify.EVENTS:
        m = messages.dm(event, REQ, {"reason": "x", "error": "y", "version": 3}, None, "https://hub.exemplo", NOW)
        assert m["embeds"][0]["title"].startswith("#128")
    approved = messages.dm("approved", REQ, {}, {"github_login": "dba-bia", "discord_user_id": None}, "", NOW)
    assert approved["embeds"][0]["fields"][0]["value"] == "**dba-bia**"
    assert approved["components"] == [] and "url" not in approved["embeds"][0]  # sem HUB_PUBLIC_URL, sem link
    failed = messages.dm("generation_failed", REQ, {"error": "a coluna ```x``` já existe"}, None, "", NOW)
    assert failed["embeds"][0]["fields"][0]["value"].count("```") == 2


def test_lembrete_e_aviso_de_dm_fechada():
    items = [{"id": 121, "title": "Criar tabela faturas", "hours": 14.2}]
    m = messages.reminder(items, "777", 6, "https://hub.exemplo", NOW)
    assert m["content"] == "<@&777> 1 requisição na Fila do DBA há mais de 6 h úteis"
    assert m["embeds"][0]["description"] == "`#121` Criar tabela faturas · 14 h úteis"
    assert m["allowed_mentions"] == {"parse": [], "roles": ["777"]}
    blocked = messages.dm_blocked("111", "https://hub.exemplo")
    assert blocked["content"].startswith("<@111> tentei te mandar uma mensagem") and "embeds" not in blocked
    assert blocked["allowed_mentions"] == {"parse": [], "users": ["111"]}


# --- Discord simulado ------------------------------------------------------

class FakeDiscord:
    """A API do Discord simulada: DM aberta no canal `dm-<id>`; `dm_reply` decide a resposta da DM."""

    def __init__(self, dm_reply=(200, {"id": "m1"})):
        self.dm_reply, self.sent = dm_reply, []
        self.client = Discord("token-de-teste", httpx.Client(transport=httpx.MockTransport(self.handle)))

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path.endswith("/users/@me/channels"):
            return httpx.Response(200, json={"id": f"dm-{body['recipient_id']}"})
        channel = request.url.path.split("/")[-2]
        self.sent.append((channel, body))
        if channel.startswith("dm-"):
            status, data = self.dm_reply
            return httpx.Response(status, json=data)
        return httpx.Response(200, json={"id": "m2"})


def cfg(**over):
    base = NotifierConfig(bot_token="t", channel_id="canal", role_id="777", public_url="https://hub.exemplo",
                          hours=HOURS, stale_hours=6, reminder_check_minutes=30, poll_seconds=1)
    return dataclasses.replace(base, **over)


@pytest.fixture()
def linked(client):
    """Ana (dev, sem can_merge) e Bia (dba, com can_merge) com o Discord vinculado; nada pendente de outros testes."""
    sql(client, "UPDATE notifications SET status = 'skipped' WHERE status = 'pending'")
    sql(client, "UPDATE users SET discord_user_id = '111', discord_username = 'ana' WHERE github_id = 1001")
    sql(client, "UPDATE users SET discord_user_id = '222', discord_username = 'bia' WHERE github_id = 1002")
    yield client
    sql(client, """UPDATE users SET discord_user_id = NULL, discord_username = NULL, discord_dm_blocked_warned_at = NULL
                   WHERE github_id IN (1001, 1002)""")
    sql(client, "UPDATE notifications SET status = 'skipped' WHERE status = 'pending'")


def pending(c, request_id):
    return sql(c, "SELECT * FROM notifications WHERE request_id = %s ORDER BY id", (request_id,))


def own_conn():
    """Conexão própria em autocommit, como a do hub-notifier (as do pool da API não são)."""
    return psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                           options="-c search_path=hub")


def run_one(c, fake, **over):
    with own_conn() as conn:
        return send_one(conn, fake.client, cfg(**over))


def test_decisao_do_dba_grava_a_dm_de_quem_pediu(linked):
    req, mig = ready(linked)
    assert decide(client_as(linked, 1002), mig, "rejected", "Falta índice").status_code == 201
    [n] = pending(linked, req)
    assert (n["event"], n["status"], n["payload"]["reason"]) == ("rejected_dba", "pending", "Falta índice")
    assert n["payload"]["by_user_id"] == user_id(linked, 1002)


def test_merge_so_avisa_quem_nao_pode_fazer_merge(linked):
    ana, _ = ready(linked)
    bia, _ = ready(linked, requester=1002)
    with linked.app.state.pool.connection() as conn:
        notify.enqueue(conn, "merged", ana, {"by_user_id": user_id(linked, 1002)})
        notify.enqueue(conn, "merged", bia, {"by_user_id": user_id(linked, 1002)})
    assert [n["event"] for n in pending(linked, ana)] == ["merged"]
    assert pending(linked, bia) == []


def test_sem_discord_vinculado_nao_grava(client):
    sql(client, "UPDATE users SET discord_user_id = NULL WHERE github_id = 1001")
    req, _ = ready(client)
    with client.app.state.pool.connection() as conn:
        notify.enqueue(conn, "approved", req)
    assert pending(client, req) == []


def test_dm_enviada(linked):
    req, _ = ready(linked)
    with linked.app.state.pool.connection() as conn:
        notify.enqueue(conn, "approved", req, {"by_user_id": user_id(linked, 1002)})
    fake = FakeDiscord()
    assert run_one(linked, fake) is True
    [(channel, body)] = fake.sent
    assert channel == "dm-111" and body["embeds"][0]["fields"][0]["value"] == "<@222>"
    assert pending(linked, req)[0]["status"] == "sent"
    assert run_one(linked, fake) is False  # nada mais pendente


def test_dm_fechada_avisa_no_canal_sem_o_conteudo_uma_vez_por_dia(linked):
    a, _ = ready(linked)
    b, _ = ready(linked)
    with linked.app.state.pool.connection() as conn:
        notify.enqueue(conn, "approved", a)
        notify.enqueue(conn, "rejected_dba", b, {"reason": "segredo"})
    fake = FakeDiscord(dm_reply=(403, {"code": 50007, "message": "Cannot send messages to this user"}))
    run_one(linked, fake)
    run_one(linked, fake)
    in_channel = [body for channel, body in fake.sent if channel == "canal"]
    assert len(in_channel) == 1                                     # o segundo bloqueio no mesmo dia não avisa de novo
    assert in_channel[0]["content"].startswith("<@111> tentei te mandar uma mensagem")
    assert "Adicionar email" not in json.dumps(in_channel[0]) and "segredo" not in json.dumps(in_channel[0])
    assert {n["status"] for n in pending(linked, a) + pending(linked, b)} == {"skipped"}


def test_limite_do_discord_e_erro_tentam_de_novo(linked):
    req, _ = ready(linked)
    with linked.app.state.pool.connection() as conn:
        notify.enqueue(conn, "approved", req)
    run_one(linked, FakeDiscord(dm_reply=(429, {"retry_after": 120})))
    [n] = pending(linked, req)
    assert n["status"] == "pending" and n["attempts"] == 0 and n["next_attempt_at"] > n["created_at"] + timedelta(seconds=100)
    sql(linked, "UPDATE notifications SET next_attempt_at = now() WHERE id = %s", (n["id"],))
    run_one(linked, FakeDiscord(dm_reply=(500, {"message": "fora do ar"})))
    [n] = pending(linked, req)
    assert n["status"] == "pending" and n["attempts"] == 1 and "500" in n["last_error"]


def test_lembrete_da_fila_parada(linked):
    old, _ = ready(linked)
    sql(linked, "UPDATE requests SET awaiting_dba_since = now() - interval '10 days' WHERE id = %s", (old,))
    fake = FakeDiscord()
    tuesday = datetime.now(SP).replace(hour=15)
    tuesday += timedelta(days=(1 - tuesday.weekday()) % 7 or 7)  # a próxima terça, 15h: dentro do expediente
    with own_conn() as conn:
        assert remind(conn, fake.client, cfg(), tuesday) is True
        assert remind(conn, fake.client, cfg(), tuesday + timedelta(hours=1)) is False   # já lembrada
        assert remind(conn, fake.client, cfg(), tuesday.replace(hour=20)) is False       # fora do expediente
    [(channel, body)] = fake.sent
    assert channel == "canal" and body["content"].startswith("<@&777> ")
    assert f"`#{old}`" in body["embeds"][0]["description"]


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
