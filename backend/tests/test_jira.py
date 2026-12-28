"""Demanda do Jira na requisição: conectar a conta (OAuth da Atlassian), buscar (páginas, "Suas demandas", link
colado), ícone do tipo, demanda obrigatória ao criar e corrigir, e o MCP.

A Atlassian é simulada com httpx.MockTransport (app.state.jira_http): nenhuma chamada de verdade sai daqui.
"""
import json
import re
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.db import CONN_OPTIONS
from tests.test_api import API, client, client_as, login, new_request  # noqa: F401 (client é fixture)
from tests.test_mcp import REQ, call, new_token, state  # noqa: F401 (state é fixture)
from tests.test_review import sql

BASE = "https://feng-teste.atlassian.net"
CLOUD = "cloud-1"
ICON = "/rest/api/2/universal_avatar/view/type/issuetype/avatar/10322?size=medium"


def issue(key, summary, status="Em progresso", category="indeterminate", mine=False):
    return {"key": key, "mine": mine,
            "fields": {"summary": summary, "status": {"name": status, "statusCategory": {"key": category}},
                       "issuetype": {"name": "Tarefa", "iconUrl": f"https://api.atlassian.com/ex/jira/{CLOUD}{ICON}"},
                       "project": {"name": key.split("-")[0] + " projeto", "key": key.split("-")[0]},
                       "updated": "2026-12-08T10:00:00.000-0300"}}


ISSUES = [issue("DB-312", "Telefone de alerta no Power BI", mine=True),
          issue("FLA-11702", "Alerta por telefone", "Backlog", "new", mine=True),
          issue("DB-300", "Alertas no Discord", "Concluído", "done", mine=True)]
ISSUES += [issue(f"COB-{n}", f"COB NEWS #{n}") for n in range(1, 31)]


class Atlassian:
    """A Atlassian simulada: OAuth, sites autorizados e a API do Jira (pela api.atlassian.com e pelo site)."""

    def __init__(self, issues=None, status=200, sites=None):
        self.issues = {i["key"]: i for i in (issues or ISSUES)}
        self.status, self.calls, self.jqls = status, [], []
        self.sites = sites if sites is not None else [{"id": CLOUD, "url": BASE, "name": "feng"}]
        self.refreshes, self.revoked = 0, False

    def _search(self, body):
        jql = body["jql"]
        self.jqls.append(jql)
        proj = re.search(r'project = "(\w+)"', jql)
        if proj and not any(k.startswith(proj.group(1) + "-") for k in self.issues):
            return httpx.Response(400, json={"errorMessages": [f"O valor '{proj.group(1)}' não existe"]})
        words = re.findall(r'(?:text|summary) ~ "([^"*]+)\*"', jql)
        haystack = (lambda i: i["fields"]["summary"] + " " + i.get("body", "")) if "text ~" in jql \
            else (lambda i: i["fields"]["summary"])
        out = []
        for k, i in self.issues.items():
            hit = all(any(t.lower().startswith(w.lower()) for t in re.findall(r"\w+", haystack(i))) for w in words) \
                and (bool(words) or not proj)
            if proj and k.startswith(proj.group(1) + "-"):
                hit = True
            if "currentUser()" in jql and not i["mine"]:
                hit = False
            if "statusCategory != Done" in jql and i["fields"]["status"]["statusCategory"]["key"] == "done":
                hit = False
            if f'key != "{k}"' in jql:
                hit = False
            linked = re.search(r'linkedIssues\("([^"]+)"\)', jql)
            if linked:
                hit = linked.group(1) in i.get("links", ())
            if hit:
                out.append(i)
        start = int(body.get("nextPageToken") or 0)
        page = out[start:start + body["maxResults"]]
        nxt = str(start + body["maxResults"]) if start + body["maxResults"] < len(out) else None
        return httpx.Response(200, json={"issues": page, **({"nextPageToken": nxt} if nxt else {})})

    def handle(self, request: httpx.Request) -> httpx.Response:
        url, path = request.url, request.url.path
        body = json.loads(request.content) if request.content else None
        self.calls.append((request.method, str(url), body, request.headers.get("authorization")))
        if url.host == "auth.atlassian.com":
            if body["grant_type"] == "refresh_token":
                if self.revoked:
                    return httpx.Response(403, json={"error": "unauthorized_client"})
                self.refreshes += 1
                return httpx.Response(200, json={"access_token": f"acc-{self.refreshes}",
                                                 "refresh_token": f"ref-{self.refreshes}", "expires_in": 3600})
            assert body["code"] == "code-ok"
            return httpx.Response(200, json={"access_token": "acc-0", "refresh_token": "ref-0", "expires_in": 3600})
        if path == "/oauth/token/accessible-resources":
            return httpx.Response(200, json=self.sites)
        path = path.removeprefix(f"/ex/jira/{CLOUD}")
        if self.status != 200:
            return httpx.Response(self.status, json={"errorMessages": ["recusado"]})
        if path == "/rest/api/3/myself":
            return httpx.Response(200, json={"accountId": "acc-jean", "displayName": "Jean Lima",
                                             "emailAddress": "jean@feng.com"})
        if path == "/rest/api/3/search/jql":
            return self._search(body)
        if path.startswith("/rest/api/3/issue/") and path.endswith("/comment"):
            key = path.split("/")[-2]
            return httpx.Response(200, json={"comments": self.issues.get(key, {}).get("comments", [])})
        if path.startswith("/rest/api/3/issue/"):
            key = path.rsplit("/", 1)[1]
            if key in self.issues:
                return httpx.Response(200, json=self.issues[key])
            return httpx.Response(404, json={"errorMessages": ["Issue does not exist"]})
        if url.host.endswith("atl-paas.net"):
            return httpx.Response(200, content=b"\x89PNG-iniciais", headers={"content-type": "image/png"})
        if url.host == "secure.gravatar.com":
            assert url.params["d"] == "404"
            return httpx.Response(404)
        if path.startswith("/rest/api/2/universal_avatar/"):
            return httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
        return httpx.Response(500)

    def install(self, c, oauth=True, service=False):
        s = c.app.state.settings
        c.app.state.settings = replace(
            s, jira_base_url=BASE,
            jira_client_id="cid" if oauth else "", jira_client_secret="csecret" if oauth else "",
            jira_redirect_uri="http://hub.test/api/v1/me/jira/callback" if oauth else "",
            jira_email="hub@feng.com" if service else "", jira_api_token="tok" if service else "")
        c.app.state.jira_http = httpx.Client(transport=httpx.MockTransport(self.handle))
        c.app.state.jira_cache = None
        c.app.state.jira_icons = None
        c.app.state.jira_details = None
        c.app.state.jira_avatars = None
        sql(c, "DELETE FROM jira_accounts")
        return self


def connect(c):
    """Faz o vínculo inteiro: /me/jira/link → (Atlassian) → /me/jira/callback."""
    r = c.get(f"{API}/me/jira/link", follow_redirects=False)
    assert r.status_code == 302, r.text
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    r = c.get(f"{API}/me/jira/callback", params={"code": "code-ok", "state": state}, follow_redirects=False)
    assert r.status_code == 302
    return r.headers["location"]


@pytest.fixture()
def atl(client):
    return Atlassian().install(login(client))


@pytest.fixture()
def connected(client, atl):
    assert connect(client).endswith("/integrar?aba=jira&jira=ok")
    return atl


def search(c, **params):
    r = c.get(f"{API}/jira/issues", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_sem_jira_no_hub_a_demanda_nao_e_obrigatoria(client):
    login(client)
    st = client.get(f"{API}/jira").json()
    assert st["configured"] is False and st["required"] is False and st["connected"] is False
    assert new_request(client).status_code == 201
    r = new_request(client, jira_issue="DB-312")
    assert r.status_code == 400 and "conecte sua conta" in r.json()["detail"]
    assert client.get(f"{API}/me/jira/link", follow_redirects=False).status_code == 404


def test_conectar_a_conta(client, atl):
    st = client.get(f"{API}/jira").json()
    assert st | {"account": None} == {"configured": True, "required": True, "base_url": BASE, "can_connect": True,
                                      "can_paste": False, "connected": False, "account": None}
    r = client.get(f"{API}/me/jira/link", follow_redirects=False)
    q = parse_qs(urlsplit(r.headers["location"]).query)
    assert r.headers["location"].startswith("https://auth.atlassian.com/authorize?")
    assert q["audience"] == ["api.atlassian.com"] and "offline_access" in q["scope"][0]
    assert connect(client).endswith("jira=ok")
    st = client.get(f"{API}/jira").json()
    assert st["connected"] and st["account"]["name"] == "Jean Lima" and st["account"]["email"] == "jean@feng.com"
    row = sql(client, "SELECT cloud_id, access_token, refresh_token FROM jira_accounts")[0]
    assert row["cloud_id"] == CLOUD and b"acc-0" not in bytes(row["access_token"])  # cifrado
    # state que não começou aqui
    r = client.get(f"{API}/me/jira/callback", params={"code": "code-ok", "state": "1.2.3.4"}, follow_redirects=False)
    assert r.headers["location"].endswith("jira=state")
    assert client.delete(f"{API}/me/jira").status_code == 204
    assert client.get(f"{API}/jira").json()["connected"] is False


def test_conta_sem_o_jira_da_feng(client):
    Atlassian(sites=[{"id": "x", "url": "https://outra.atlassian.net"}]).install(login(client))
    assert connect(client).endswith("jira=sem_acesso")
    assert sql(client, "SELECT count(*) AS n FROM jira_accounts")[0]["n"] == 0


def test_busca_por_palavra_e_projeto_com_paginas(client, connected):
    page = search(client, q="COB-")  # com o hífen: só o projeto
    assert 'project = "COB"' in connected.jqls[-1] and "summary ~" not in connected.jqls[-1]
    assert "ORDER BY lastViewed DESC, updated DESC" in connected.jqls[-1]
    assert len(page["items"]) == 20 and page["next"]
    assert page["items"][0]["key"].startswith("COB-")
    assert page["items"][0]["type_icon"] == ICON and page["items"][0]["project_key"] == "COB"
    rest = search(client, q="COB-", cursor=page["next"])
    assert len(rest["items"]) == 10 and rest["next"] is None
    assert {i["key"] for i in page["items"]}.isdisjoint(i["key"] for i in rest["items"])
    assert connected.calls[-1][3] == "Bearer acc-0"  # a conta da pessoa
    # prefixo de palavra no título; "COB" sem hífen traz o projeto e os títulos
    assert [i["key"] for i in search(client, q="telef")["items"]] == ["DB-312", "FLA-11702"]
    search(client, q="cob")
    assert '(project = "COB" OR summary ~ "cob*")' in connected.jqls[-1]


def test_sem_nada_no_titulo_busca_no_texto(client, atl):
    atl.issues["DB-312"]["body"] = "cobre todos os projetos"
    atl.issues.update({f"TXT-{n}": {**issue(f"TXT-{n}", f"Outra {n}"), "body": "cobre também"} for n in range(25)})
    assert connect(client).endswith("jira=ok")
    page = search(client, q="cobre")
    assert 'text ~ "cobre*"' in atl.jqls[-1] and len(page["items"]) == 20
    assert page["next"].startswith("t:")  # a próxima página continua no texto
    rest = search(client, q="cobre", cursor=page["next"])
    assert 'text ~ "cobre*"' in atl.jqls[-1] and len(rest["items"]) == 6 and rest["next"] is None


def test_projeto_que_nao_existe_busca_so_pelo_texto(client, connected):
    assert [i["key"] for i in search(client, q="alerta")["items"]] == ["DB-312", "FLA-11702", "DB-300"]
    assert search(client, q="zz")["items"] == []
    assert 'project = "ZZ"' in connected.jqls[-2] and "project" not in connected.jqls[-1]


def test_chave_digitada_vem_primeiro_e_link_colado_so_ela(client, connected):
    items = search(client, q="db-312")["items"]
    assert items[0]["key"] == "DB-312"
    assert [i["key"] for i in search(client, q=f"{BASE}/browse/FLA-11702?atlOrigin=x")["items"]] == ["FLA-11702"]
    link = f"{BASE}/jira/software/projects/DB/boards/1?selectedIssue=DB-300"
    assert [i["key"] for i in search(client, q=link)["items"]] == ["DB-300"]
    assert search(client, q=f"{BASE}/browse/DB-999")["items"] == []


def test_suas_demandas_sem_as_concluidas_e_recentes(client, connected):
    keys = [i["key"] for i in search(client, mine="true")["items"]]
    assert keys == ["DB-312", "FLA-11702"]  # DB-300 está concluída
    assert "currentUser()" in connected.jqls[-1] and "statusCategory != Done" in connected.jqls[-1]
    search(client)
    assert "issueHistory()" in connected.jqls[-1] and "ORDER BY lastViewed DESC" in connected.jqls[-1]


def test_busca_sem_conectar_409(client, atl):
    r = client.get(f"{API}/jira/issues", params={"q": "cob"})
    assert r.status_code == 409 and "Integrações → Jira" in r.json()["detail"]


def test_token_renovado_e_conexao_expirada(client, connected):
    sql(client, "UPDATE jira_accounts SET expires_at = now() - interval '1 minute'")
    search(client, q="cob")
    assert connected.refreshes == 1 and connected.calls[-1][3] == "Bearer acc-1"
    row = sql(client, "SELECT expires_at > now() AS ok, refresh_token FROM jira_accounts")[0]
    assert row["ok"]
    search(client, q="cob")
    assert connected.refreshes == 1  # não renova de novo enquanto vale
    sql(client, "UPDATE jira_accounts SET expires_at = now() - interval '1 minute'")
    connected.revoked = True
    r = client.get(f"{API}/jira/issues", params={"q": "cob"})
    assert r.status_code == 409 and "expirou" in r.json()["detail"]
    assert client.get(f"{API}/jira").json()["connected"] is False


def test_jira_recusa_a_conta_da_pessoa(client, connected):
    connected.status = 401
    r = client.get(f"{API}/jira/issues", params={"q": "cob"})
    assert r.status_code == 409 and "Integrações → Jira" in r.json()["detail"]
    connected.status = 500
    assert client.get(f"{API}/jira/issues", params={"q": "cob"}).status_code == 502


def test_icone_do_tipo(client, connected):
    r = client.get(f"{API}/jira/icon", params={"path": ICON})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png" and r.content == b"\x89PNG"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    n = len(connected.calls)
    client.get(f"{API}/jira/icon", params={"path": ICON})
    assert len(connected.calls) == n  # do cache
    assert client.get(f"{API}/jira/icon", params={"path": "/rest/api/3/myself"}).status_code == 404


def test_demanda_com_status_e_cache(client, connected):
    r = client.get(f"{API}/jira/issues/db-312")
    assert r.status_code == 200 and r.json()["key"] == "DB-312" and r.json()["url"] == f"{BASE}/browse/DB-312"
    n = len(connected.calls)
    client.get(f"{API}/jira/issues/DB-312")
    assert len(connected.calls) == n
    assert client.get(f"{API}/jira/issues/DB-999").status_code == 404
    assert client.get(f"{API}/jira/issues/nada").status_code == 400


def test_criar_exige_a_demanda(client, connected):
    r = new_request(client)
    assert r.status_code == 400 and "Vincule a demanda do Jira" in r.json()["detail"]
    r = new_request(client, jira_issue="db-312")
    assert r.status_code == 201, r.text
    assert r.json()["jira"] == {"key": "DB-312", "summary": "Telefone de alerta no Power BI"}
    r = new_request(client, jira_issue=f"{BASE}/browse/FLA-11702")  # o link colado também vale
    assert r.status_code == 201 and r.json()["jira"]["key"] == "FLA-11702"
    r = new_request(client, jira_issue="DB-999")
    assert r.status_code == 400 and "DB-999" in r.json()["detail"]


def test_sem_conectar_cola_a_chave_com_a_conta_de_servico(client):
    atl = Atlassian().install(login(client), service=True)
    assert client.get(f"{API}/jira").json()["can_paste"] is True
    r = new_request(client, jira_issue="DB-312")
    assert r.status_code == 201, r.text
    assert atl.calls[-1][3].startswith("Basic ") and atl.calls[-1][1].startswith(BASE)
    assert new_request(client).status_code == 400


def test_trocar_mas_nao_tirar(client, connected):
    rid = new_request(client, jira_issue="DB-312").json()["id"]
    sql(client, "UPDATE requests SET status = 'approved' WHERE id = %s", (rid,))
    r = client.patch(f"{API}/requests/{rid}", json={"jira_issue": "FLA-11702"})
    assert r.status_code == 200, r.text
    assert r.json()["jira"] == {"key": "FLA-11702", "summary": "Alerta por telefone"}
    assert r.json()["status"] == "approved"  # só a demanda: não gera de novo nem perde a aprovação
    r = client.patch(f"{API}/requests/{rid}", json={"jira_issue": None})
    assert r.status_code == 400 and "obrigatória" in r.json()["detail"]
    r = client.patch(f"{API}/requests/{rid}", json={"title": "Outro título de teste"})
    assert r.json()["jira"]["key"] == "FLA-11702" and r.json()["status"] == "awaiting_publish"
    assert client_as(client, 1002).patch(f"{API}/requests/{rid}", json={"title": "De outra pessoa"}).status_code == 403


def test_mcp_exige_e_confere_a_demanda(state):
    client = state
    Atlassian().install(login(client))
    connect(client)
    token = new_token(client)["token"]
    is_error, text = call(client, token, "previa_requisicao", {"requisicao": REQ})
    assert is_error and "Vincule a demanda do Jira" in text
    req = {**REQ, "jira_issue": "DB-312"}
    _, preview = call(client, token, "previa_requisicao", {"requisicao": req})
    assert preview["ok"] and preview["jira"]["summary"] == "Telefone de alerta no Power BI"
    _, created = call(client, token, "criar_requisicao", {"requisicao": req, "preview_id": preview["preview_id"]})
    assert created["jira"] == {"key": "DB-312", "summary": "Telefone de alerta no Power BI",
                               "url": f"{BASE}/browse/DB-312"}
    is_error, text = call(client, token, "previa_requisicao", {"requisicao": {**REQ, "jira_issue": "DB-999"}})
    assert is_error and "DB-999" in text


AVATAR = "https://avatar-management--avatars.us-west-2.prod.public.atl-paas.net/acc-jean/48"
GRAVATAR = ("https://secure.gravatar.com/avatar/abc?d=https%3A%2F%2Favatar-management--avatars.us-west-2.prod."
            "public.atl-paas.net%2Finitials%2FLF-1.png&s=48")
DOC = {"type": "doc", "version": 1, "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Oi"}]}]}


def epic_world():
    """DB-288 é um épico (nível 2, como o TECH Epic da FENG); DB-301 e DB-290 estão ligadas a ele por "Atende"."""
    epic = issue("DB-288", "Protótipo de hub de migrations", "BACKLOG", "new")
    epic["fields"]["issuetype"] = {"name": "TECH Epic", "hierarchyLevel": 2, "iconUrl": ""}
    link = {"type": {"name": "Atende"}, "outwardIssue": {"key": "DB-288", "fields": epic["fields"]}}
    a = issue("DB-301", "Integração com o Jira", "BACKLOG", "new")
    a["fields"].update({"description": DOC, "priority": {"name": "Baixa"}, "labels": ["DB"],
                        "assignee": {"displayName": "Jean Lima", "avatarUrls": {"48x48": AVATAR}},
                        "reporter": {"displayName": "Fulano", "avatarUrls": {"48x48": "https://evil.example/a.png"}},
                        "issuelinks": [link]})
    a["comments"] = [{"author": {"displayName": "Lucas", "avatarUrls": {"48x48": GRAVATAR}},
                      "created": "2026-12-10T10:00:00.000-0300", "body": DOC}]
    a["links"] = ("DB-288",)
    b = issue("DB-290", "Integração com IA", "Em validação", "indeterminate")
    b["fields"]["assignee"] = {"displayName": "Lucas", "avatarUrls": {"48x48": GRAVATAR}}
    b["links"] = ("DB-288",)
    return [epic, a, b, issue("DB-999", "Outra coisa")]


def test_detalhes_da_demanda_com_epico_e_comentarios(client):
    atl = Atlassian(epic_world()).install(login(client))
    assert connect(client).endswith("jira=ok")
    r = client.get(f"{API}/jira/issues/db-301/details")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["description"] == DOC and d["priority"] == "Baixa" and d["labels"] == ["DB"]
    assert d["assignee"] == {"name": "Jean Lima", "avatar": AVATAR}
    assert d["reporter"] == {"name": "Fulano", "avatar": None}  # foto fora dos endereços da Atlassian
    assert d["epic"]["key"] == "DB-288" and d["children"] is None
    assert d["comments"][0]["author"]["name"] == "Lucas" and d["comments"][0]["body"] == DOC
    n = len(atl.calls)
    client.get(f"{API}/jira/issues/DB-301/details")
    assert len(atl.calls) == n  # do cache

    e = client.get(f"{API}/jira/issues/DB-288/details").json()
    assert e["epic"] is None and 'linkedIssues("DB-288")' in atl.jqls[-1]
    ch = e["children"]
    assert [i["key"] for i in ch["items"]] == ["DB-301", "DB-290"]
    assert (ch["total"], ch["done"], ch["in_progress"], ch["todo"], ch["more"]) == (2, 0, 1, 1, False)
    assert ch["items"][1]["assignee"]["avatar"] == GRAVATAR
    assert client.get(f"{API}/jira/issues/DB-404/details").status_code == 404
    assert client.get(f"{API}/jira/issues/nada/details").status_code == 400


def test_foto_de_perfil(client, connected):
    r = client.get(f"{API}/jira/avatar", params={"url": AVATAR})
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert "default-src 'none'" in r.headers["content-security-policy"]
    # sem foto no Gravatar: a padrão da Atlassian que veio em d=
    r = client.get(f"{API}/jira/avatar", params={"url": GRAVATAR})
    assert r.status_code == 200 and r.content == b"\x89PNG-iniciais"
    for bad in ("https://evil.example/a.png", "http://secure.gravatar.com/avatar/x",
                "https://avatar-management--avatars.us-west-2.prod.public.atl-paas.net.evil.com/x"):
        assert client.get(f"{API}/jira/avatar", params={"url": bad}).status_code == 404


def test_buscas_em_paralelo_nao_travam_o_pool(client, connected):
    # Cada busca segura uma conexão do pool (a da requisição) e lê o token da pessoa. Se o token viesse de uma segunda
    # conexão do mesmo pool, buscas juntas (uma por letra digitada) travariam todas esperando a segunda (PoolTimeout).
    import time
    from concurrent.futures import ThreadPoolExecutor

    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    handle = connected.handle

    def slow(request):
        time.sleep(0.3)                                  # a ida e volta à Atlassian, segurando a conexão da requisição
        return handle(request)

    client.app.state.jira_http = httpx.Client(transport=httpx.MockTransport(slow))
    original = client.app.state.pool
    small = ConnectionPool(client.app.state.settings.database_url, min_size=1, max_size=2, timeout=3,
                           kwargs={"row_factory": dict_row, "options": CONN_OPTIONS}, open=True)
    client.app.state.pool = small
    try:
        with ThreadPoolExecutor(6) as ex:
            codes = list(ex.map(lambda q: client.get(f"{API}/jira/issues", params={"q": q}).status_code,
                                ["d", "db", "db-", "db-2", "db-27", "db-277"]))
    finally:
        client.app.state.pool = original
        small.close()
    assert codes == [200] * 6
