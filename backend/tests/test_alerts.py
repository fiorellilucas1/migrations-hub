"""Gestão > Alertas (GET/POST/PUT/PATCH/DELETE /alerts/rules, /alerts/discord, /alerts/people, /alerts/test).

O Discord é simulado com httpx.MockTransport (app.state.discord_http): nenhuma mensagem de verdade sai daqui.
"""
import json
import uuid
from dataclasses import replace

import httpx
import pytest

from app.alerts.render import COMPONENTS_V2, TEST_LINE
from tests.test_api import API, client, client_as, login  # noqa: F401 (fixture)
from tests.test_users import gestor, make_user, sql  # noqa: F401 (fixture)

CANAL = "100000000000000123"
CARGO = "100000000000000456"
GUILD = "900000000000000001"


def regra(**over):
    body = {"name": f"Regra {uuid.uuid4().hex[:8]}", "event": "request.approved", "channel_id": CANAL,
            "template": {"title": "Requisição #{{requisicao.id}} aprovada", "description": "{{requisicao.titulo}}"}}
    return {**body, **over}


def com_erro(r, campo=None):
    assert r.status_code == 400, r.text
    erros = r.json().get("errors") or []
    return " | ".join(f"{e['field']}: {e['message']}" for e in erros) or r.json().get("detail", "")


class Discord:
    """A API do Discord simulada: guarda o que o hub mandou e responde o que o teste combinou."""

    def __init__(self, guild_status=200, send_status=200, send_body=None):
        self.calls, self.guild_status = [], guild_status
        self.send_status, self.send_body = send_status, send_body or {"id": "m1"}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, path, body))
        if request.method == "GET":
            if self.guild_status != 200:
                return httpx.Response(self.guild_status, json={"message": "Missing Access", "code": 50001})
            if path.endswith("/channels"):
                return httpx.Response(200, json=[
                    {"id": "11", "type": 0, "name": "geral", "position": 1, "parent_id": None},
                    {"id": "12", "type": 4, "name": "Banco", "position": 2},
                    {"id": "13", "type": 2, "name": "voz", "position": 0, "parent_id": "12"},
                    {"id": "14", "type": 0, "name": "alertas-b", "position": 1, "parent_id": "12"},
                    {"id": "15", "type": 5, "name": "avisos", "position": 0, "parent_id": "12"},
                    {"id": "16", "type": 4, "name": "Antes", "position": 0},
                    {"id": "17", "type": 0, "name": "primeiro", "position": 0, "parent_id": "16"}])
            if path.endswith("/roles"):
                return httpx.Response(200, json=[
                    {"id": GUILD, "name": "@everyone", "color": 0, "position": 0},
                    {"id": "21", "name": "DBA", "color": 255, "position": 3},
                    {"id": "22", "name": "Bot", "color": 0, "position": 5, "managed": True},
                    {"id": "23", "name": "Dev", "color": 0, "position": 1}])
            return httpx.Response(200, json=[{"id": "31", "name": "ok", "animated": False},
                                             {"id": "32", "name": "dança", "animated": True}])
        if path.endswith("/users/@me/channels"):
            return httpx.Response(200, json={"id": f"dm-{body['recipient_id']}"})
        return httpx.Response(self.send_status, json=self.send_body)

    def install(self, c, token="t0k3n", guild=GUILD):
        c.app.state.settings = replace(c.app.state.settings, discord_bot_token=token, discord_guild_id=guild)
        c.app.state.discord_http = httpx.Client(transport=httpx.MockTransport(self.handle))
        c.app.state.discord_cache = None
        return self


@pytest.fixture()
def vinculado(client, gestor):  # noqa: F811
    """O gestor com o Discord vinculado (devolve o cliente e o id dele no Discord)."""
    cli, uid = gestor
    discord_id = str(uuid.uuid4().int % 10**17 + 10**17)
    sql(client, "UPDATE users SET discord_user_id = %s WHERE id = %s", (discord_id, uid))
    return cli, discord_id


# --- permissão -------------------------------------------------------------

def test_so_gestor_em_todas_as_rotas(client):  # noqa: F811
    login(client)  # dev-ana: não é gestora
    corpo = {"rule": regra(), "target": "channel"}
    chamadas = [
        client.get(f"{API}/alerts/catalog"), client.get(f"{API}/alerts/rules"),
        client.post(f"{API}/alerts/rules", json=regra()), client.get(f"{API}/alerts/rules/1"),
        client.put(f"{API}/alerts/rules/1", json=regra()), client.patch(f"{API}/alerts/rules/1", json={"enabled": False}),
        client.delete(f"{API}/alerts/rules/1"), client.get(f"{API}/alerts/discord"),
        client.get(f"{API}/alerts/people"), client.post(f"{API}/alerts/test", json=corpo)]
    assert [r.status_code for r in chamadas] == [403] * len(chamadas)


# --- catálogo e regras -----------------------------------------------------

def test_catalogo(gestor):
    cli, _ = gestor
    cat = cli.get(f"{API}/alerts/catalog").json()
    assert "request.approved" in {e["key"] for e in cat["events"]}
    assert {"key", "label"} <= set(cat["links"][0])


def test_crud_grava_quem_mexeu(client, gestor):  # noqa: F811
    cli, uid = gestor
    r = cli.post(f"{API}/alerts/rules", json=regra(name="Minha regra", role_ids=[CARGO],
                                                    conditions={"skip_self": True}))
    assert r.status_code == 201, r.text
    rule = r.json()
    assert rule["name"] == "Minha regra" and rule["seed_key"] is None and rule["enabled"] is True
    assert rule["channel_id"] == CANAL and rule["role_ids"] == [CARGO] and rule["conditions"]["skip_self"] is True
    assert rule["updated_by_login"].startswith("gestor-")
    row = sql(client, "SELECT created_by, updated_by FROM alert_rules WHERE id = %s", (rule["id"],))[0]
    assert row["created_by"] == uid and row["updated_by"] == uid

    assert cli.get(f"{API}/alerts/rules/{rule['id']}").json()["id"] == rule["id"]
    r = cli.put(f"{API}/alerts/rules/{rule['id']}", json=regra(name="Outro nome", dm_requester=True))
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Outro nome" and r.json()["dm_requester"] is True and r.json()["role_ids"] == []
    assert any(x["id"] == rule["id"] for x in cli.get(f"{API}/alerts/rules").json()["items"])

    assert cli.delete(f"{API}/alerts/rules/{rule['id']}").status_code == 204
    assert cli.get(f"{API}/alerts/rules/{rule['id']}").status_code == 404
    assert cli.delete(f"{API}/alerts/rules/{rule['id']}").status_code == 404


def test_lista_ordenada_pelo_nome_e_traz_as_semeadas(gestor):
    cli, _ = gestor
    items = cli.get(f"{API}/alerts/rules").json()["items"]
    nomes = [i["name"].lower() for i in items]
    assert nomes == sorted(nomes)
    semeadas = [i for i in items if i["seed_key"]]
    assert len(semeadas) >= 7 and all(isinstance(i["template"]["footer"], dict) for i in semeadas)


def test_regra_inexistente_404(gestor):
    cli, _ = gestor
    assert cli.get(f"{API}/alerts/rules/99999999").status_code == 404
    assert cli.put(f"{API}/alerts/rules/99999999", json=regra()).status_code == 404
    assert cli.patch(f"{API}/alerts/rules/99999999", json={"enabled": True}).status_code == 404


def test_liga_e_desliga(client, gestor):  # noqa: F811
    cli, _ = gestor
    rule = cli.post(f"{API}/alerts/rules", json=regra()).json()
    r = cli.patch(f"{API}/alerts/rules/{rule['id']}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert sql(client, "SELECT enabled FROM alert_rules WHERE id = %s", (rule["id"],))[0]["enabled"] is False
    assert cli.patch(f"{API}/alerts/rules/{rule['id']}", json={"enabled": True}).json()["enabled"] is True


@pytest.mark.parametrize("mudanca,trecho", [
    ({"channel_id": None}, "destino"),
    ({"channel_id": None, "role_ids": [CARGO], "dm_requester": True}, "canal"),
    ({"template": {"title": "Oi {{nao_existe}}"}}, "nao_existe"),
    ({"conditions": {"kinds": ["apply"]}}, "kinds"),
    ({"event": "users.permissions_changed", "dm_requester": True}, "quem pediu"),
    ({"event": "evento.que.nao.existe"}, "evento"),
])
def test_validacoes(gestor, mudanca, trecho):
    cli, _ = gestor
    for r in (cli.post(f"{API}/alerts/rules", json=regra(**mudanca)),
              cli.post(f"{API}/alerts/test", json={"rule": regra(**mudanca), "target": "channel"})):
        assert trecho in com_erro(r)


def test_pessoa_inexistente_ou_inativa_400(client, gestor):  # noqa: F811
    cli, _ = gestor
    _, inativa = make_user(client, f"inativa-{uuid.uuid4().hex[:6]}", is_active=False)
    for campo in ("user_ids", "mention_user_ids"):
        for pessoa in (inativa, 2_000_000_000):
            r = cli.post(f"{API}/alerts/rules", json=regra(**{campo: [pessoa]}))
            assert "não existe ou está desativada" in com_erro(r)
    assert cli.put(f"{API}/alerts/rules/99999999", json=regra(user_ids=[inativa])).status_code == 404


def test_pessoa_ativa_vale(client, gestor):  # noqa: F811
    cli, _ = gestor
    _, uid = make_user(client, f"ativa-{uuid.uuid4().hex[:6]}")
    r = cli.post(f"{API}/alerts/rules", json=regra(user_ids=[uid], mention_user_ids=[uid]))
    assert r.status_code == 201 and r.json()["user_ids"] == [uid] and r.json()["mention_user_ids"] == [uid]


# --- pessoas ---------------------------------------------------------------

def test_pessoas(client, gestor):  # noqa: F811
    cli, _ = gestor
    prefixo = f"pessoa-{uuid.uuid4().hex[:6]}"
    for i in range(3):
        make_user(client, f"{prefixo}-{i}")
    make_user(client, f"{prefixo}-off", is_active=False)
    items = cli.get(f"{API}/alerts/people", params={"q": prefixo}).json()["items"]
    assert [p["github_login"] for p in items] == [f"{prefixo}-{i}" for i in range(3)]
    assert set(items[0]) == {"id", "github_login", "name", "discord_user_id"}
    assert len(cli.get(f"{API}/alerts/people", params={"q": prefixo, "limit": 2}).json()["items"]) == 2
    assert cli.get(f"{API}/alerts/people", params={"q": "%"}).json()["items"] == []   # % é literal
    assert cli.get(f"{API}/alerts/people", params={"limit": 51}).status_code == 400
    assert len(cli.get(f"{API}/alerts/people").json()["items"]) <= 20
    # por ids: as pessoas já gravadas numa regra, mesmo desativadas
    _, off = make_user(client, f"{prefixo}-off2", is_active=False)
    por_id = cli.get(f"{API}/alerts/people", params={"ids": f"{off},{items[0]['id']}"}).json()["items"]
    assert {p["id"] for p in por_id} == {off, items[0]["id"]}
    assert cli.get(f"{API}/alerts/people", params={"ids": "1,x"}).status_code == 400


# --- Discord ---------------------------------------------------------------

def test_discord_sem_configuracao(client, gestor):  # noqa: F811
    cli, _ = gestor
    cli.app.state.settings = replace(cli.app.state.settings, discord_bot_token="", discord_guild_id="")
    r = cli.get(f"{API}/alerts/discord")
    assert r.status_code == 200
    assert r.json() == {"configured": False, "error": None, "channels": [], "roles": [], "emojis": []}


def test_discord_lista_canais_cargos_e_emojis_com_cache(gestor):
    cli, _ = gestor
    fake = Discord().install(cli)
    r = cli.get(f"{API}/alerts/discord")
    assert r.status_code == 200 and r.json()["configured"] is True and r.json()["error"] is None
    assert [(c["name"], c["parent"]) for c in r.json()["channels"]] == [
        ("geral", None), ("primeiro", "Antes"), ("avisos", "Banco"), ("alertas-b", "Banco")]
    assert r.json()["roles"] == [{"id": "21", "name": "DBA", "color": 255}, {"id": "23", "name": "Dev", "color": 0}]
    assert r.json()["emojis"] == [{"id": "32", "name": "dança", "animated": True},
                                  {"id": "31", "name": "ok", "animated": False}]
    assert all(m == "GET" for m, _, _ in fake.calls)
    antes = len(fake.calls)
    assert cli.get(f"{API}/alerts/discord").json() == r.json()
    assert len(fake.calls) == antes   # a segunda veio do cache


def test_discord_recusou_devolve_o_erro_e_nao_guarda_cache(gestor):
    cli, _ = gestor
    fake = Discord(guild_status=403).install(cli)
    r = cli.get(f"{API}/alerts/discord")
    assert r.status_code == 200
    assert r.json()["configured"] is True and r.json()["error"] and r.json()["channels"] == []
    fake.guild_status = 200
    assert cli.get(f"{API}/alerts/discord").json()["error"] is None


# --- teste de envio --------------------------------------------------------

def test_teste_no_canal(gestor):
    cli, _ = gestor
    fake = Discord().install(cli)
    rule = regra(role_ids=[CARGO], dm_requester=True)
    r = cli.post(f"{API}/alerts/test", json={"rule": rule, "target": "channel"})
    assert r.status_code == 200, r.text
    assert r.json() == {"sent": [{"kind": "channel", "to": CANAL}]}
    [(metodo, caminho, corpo)] = fake.calls   # só o canal: a DM da regra não recebe o teste
    assert (metodo, caminho) == ("POST", f"/api/v10/channels/{CANAL}/messages")
    assert corpo["flags"] & COMPONENTS_V2
    assert corpo["allowed_mentions"] == {"parse": [], "roles": [CARGO]} or CARGO in json.dumps(corpo["allowed_mentions"])
    assert TEST_LINE in json.dumps(corpo)
    assert "aprovada" in json.dumps(corpo) and "{{" not in json.dumps(corpo)


def test_teste_na_minha_dm(vinculado):
    cli, discord_id = vinculado
    fake = Discord().install(cli)
    rule = regra(role_ids=[CARGO], mention_user_ids=[], dm_requester=True)
    r = cli.post(f"{API}/alerts/test", json={"rule": rule, "target": "me"})
    assert r.status_code == 200, r.text
    assert r.json() == {"sent": [{"kind": "dm", "to": discord_id}]}
    abrir, enviar = fake.calls
    assert abrir[2] == {"recipient_id": discord_id}
    assert enviar[1] == f"/api/v10/channels/dm-{discord_id}/messages"
    assert enviar[2]["allowed_mentions"] == {"parse": []}   # ninguém é notificado
    assert enviar[2]["flags"] & COMPONENTS_V2 and TEST_LINE in json.dumps(enviar[2])


def test_teste_conflitos_e_falhas(client, gestor):  # noqa: F811
    cli, _ = gestor
    cli.app.state.settings = replace(cli.app.state.settings, discord_bot_token="", discord_guild_id="")
    assert cli.post(f"{API}/alerts/test", json={"rule": regra(), "target": "channel"}).status_code == 503

    fake = Discord().install(cli)
    sem_canal = regra(channel_id=None, dm_requester=True)
    assert cli.post(f"{API}/alerts/test", json={"rule": sem_canal, "target": "channel"}).status_code == 409
    r = cli.post(f"{API}/alerts/test", json={"rule": regra(), "target": "me"})
    assert r.status_code == 409 and "Vincule" in r.json()["detail"]   # o gestor não vinculou o Discord
    assert fake.calls == []

    Discord(send_status=403, send_body={"message": "Missing Permissions", "code": 50013}).install(cli)
    r = cli.post(f"{API}/alerts/test", json={"rule": regra(), "target": "channel"})
    assert r.status_code == 502 and "Send Messages" in r.json()["detail"]


def test_teste_dm_fechada_502(vinculado):
    cli, _ = vinculado
    Discord(send_status=403, send_body={"message": "Cannot send messages to this user", "code": 50007}).install(cli)
    r = cli.post(f"{API}/alerts/test", json={"rule": regra(), "target": "me"})
    assert r.status_code == 502 and "DM" in r.json()["detail"]
