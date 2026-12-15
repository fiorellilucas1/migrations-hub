"""Integração com IA: tokens pessoais (/me/tokens, conferidos contra o contrato) e o servidor MCP (/mcp)."""
import json

import pytest
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from tests.test_api import API, client, client_as, login  # noqa: F401 (client é fixture)
from tests.test_review import sql

MCP = f"{API}/mcp"
SCOPE = "mcpteste"
COLUMNS = {
    "iam.member.id": {"type": "bigint", "default": None, "nullable": False, "identity": False, "pk": True, "pos": 1},
    "iam.member.name": {"type": "text", "default": None, "nullable": False, "identity": False, "pk": False, "pos": 2},
    "iam.member.email": {"type": "text", "default": None, "nullable": True, "identity": False, "pk": False, "pos": 3},
}
REQ = {"title": "Telefone em member", "mode": "guided", "scope": SCOPE, "input": {"operations": [
    {"type": "add_column", "table": "iam.member", "column": {"name": "telefone", "data_type": "varchar(20)"}}]}}


@pytest.fixture()
def state(client):
    sql(client, """INSERT INTO scope_schema (scope, main_version, baseline, columns, objects)
                   VALUES (%s, 1, 'whitelabel.dump', %s, %s) ON CONFLICT (scope) DO UPDATE SET columns = EXCLUDED.columns""",
        (SCOPE, Jsonb(COLUMNS), Jsonb({"indexes": [], "foreign_keys": [], "sequences": []})))
    return client


def new_token(c, name="claude-code"):
    r = c.post(f"{API}/me/tokens", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def call(c, token, tool, args=None, rpc_id=1):
    """Chama uma ferramenta do MCP (JSON-RPC por HTTP, resposta JSON). Devolve (é_erro, conteúdo)."""
    raw = TestClient(c.app)  # o MCP não é REST: fora do conferidor do contrato
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = raw.post(MCP, headers=headers, json={"jsonrpc": "2.0", "id": rpc_id, "method": "tools/call",
                                             "params": {"name": tool, "arguments": args or {}}})
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    if result.get("isError"):
        return True, text
    return False, json.loads(text)


def test_token_aparece_uma_vez_e_revoga(client):
    cli = login(client)
    created = new_token(cli)
    assert created["token"].startswith("hub_") and created["token"][:12] == created["token_prefix"]
    assert created["expires_at"] is not None  # 90 dias por padrão
    items = cli.get(f"{API}/me/tokens").json()["items"]
    assert [t["id"] for t in items][0] == created["id"] and "token" not in items[0]
    [row] = sql(client, "SELECT token_hash FROM api_tokens WHERE id = %s", (created["id"],))
    assert created["token"] not in row["token_hash"]  # só o hash fica no banco
    assert cli.delete(f"{API}/me/tokens/{created['id']}").status_code == 204
    assert created["id"] not in [t["id"] for t in cli.get(f"{API}/me/tokens").json()["items"]]
    assert cli.delete(f"{API}/me/tokens/{created['id']}").status_code == 404


def test_gestor_ve_e_revoga_tokens_dos_outros(client):
    token = new_token(login(client))
    sql(client, "UPDATE users SET can_manage_users = true WHERE github_id = 1002")
    try:
        gestor = client_as(client, 1002)
        assert token["id"] in [t["id"] for t in gestor.get(f"{API}/tokens").json()["items"]]
        assert gestor.delete(f"{API}/tokens/{token['id']}").status_code == 204
    finally:
        sql(client, "UPDATE users SET can_manage_users = false WHERE github_id = 1002")
    assert login(client).get(f"{API}/tokens").status_code == 403


def test_sem_can_create_nao_gera_token(client):
    sql(client, "UPDATE users SET can_create = false WHERE github_id = 1001")
    try:
        assert login(client).post(f"{API}/me/tokens", json={"name": "x"}).status_code == 403
    finally:
        sql(client, "UPDATE users SET can_create = true WHERE github_id = 1001")


def test_mcp_sem_token_ou_com_token_revogado(client):
    raw = TestClient(client.app)
    r = raw.post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                 headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 401 and "Integrar ao Claude" in r.json()["error"]
    cli = login(client)
    token = new_token(cli)
    cli.delete(f"{API}/me/tokens/{token['id']}")
    is_error, text = call(client, token["token"], "listar_escopos")
    assert is_error and "revogado" in text


def test_ferramentas_listadas(client):
    token = new_token(login(client))["token"]
    r = TestClient(client.app).post(MCP, json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers={
        "Accept": "application/json, text/event-stream", "Authorization": f"Bearer {token}"})
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert names == {"listar_escopos", "descrever_schema", "previa_requisicao", "criar_requisicao",
                     "corrigir_requisicao", "status_requisicao", "minhas_requisicoes"}


def test_fluxo_schema_previa_e_criacao(state):
    client = state
    token = new_token(login(client))["token"]
    _, found = call(client, token, "descrever_schema", {"escopo": SCOPE, "busca": "mail"})
    assert found["tabelas"] == [{"tabela": "iam.member", "colunas_que_batem": ["email"]}]
    _, table = call(client, token, "descrever_schema", {"escopo": SCOPE, "tabela": "iam.member"})
    assert [c["name"] for c in table["columns"]] == ["id", "name", "email"]

    # sem prévia, ou com a prévia de outro conteúdo: recusa
    is_error, text = call(client, token, "criar_requisicao", {"requisicao": REQ, "preview_id": "x" * 32})
    assert is_error and "preview_id" in text
    _, preview = call(client, token, "previa_requisicao", {"requisicao": REQ})
    assert preview["ok"] and "addColumn" in preview["file"]["content"]
    other = {**REQ, "title": "Outro título"}
    is_error, _ = call(client, token, "criar_requisicao", {"requisicao": other, "preview_id": preview["preview_id"]})
    assert is_error

    _, created = call(client, token, "criar_requisicao", {"requisicao": REQ, "preview_id": preview["preview_id"]})
    assert created["status"] == "awaiting_publish" and created["url"].endswith(f"/requests/{created['id']}")
    [row] = sql(client, """SELECT r.created_via, u.github_login FROM requests r JOIN users u ON u.id = r.requester_id
                           WHERE r.id = %s""", (created["id"],))
    assert (row["created_via"], row["github_login"]) == ("mcp", "dev-ana")
    assert login(client).get(f"{API}/requests/{created['id']}").json()["created_via"] == "mcp"

    _, status = call(client, token, "status_requisicao", {"id": created["id"]})
    assert status["id"] == created["id"] and status["status"] == "awaiting_publish"
    _, mine = call(client, token, "minhas_requisicoes", {"limite": 5})
    assert mine["items"][0]["id"] == created["id"]


def test_previa_traz_os_padroes_do_time(state):
    token = new_token(login(state))["token"]
    sql(state, """INSERT INTO lint_house_rules (key, name, target, kind, pattern, message, level)
                  VALUES ('casa-teste-mcp', 'Coluna do MCP', 'column', 'name', 'zz_.+', 'Use zz_.', 'error')""")
    try:
        _, out = call(state, token, "previa_requisicao", {"requisicao": REQ})
    finally:
        sql(state, "DELETE FROM lint_house_rules WHERE key = 'casa-teste-mcp'")
    assert out["ok"] and [p["level"] for p in out["padroes"]] == ["error"]
    assert out["padroes"][0]["message"].startswith("Coluna do MCP (coluna ") and "Use zz_." in out["padroes"][0]["message"]


def test_previa_com_erro_nao_da_preview_id(state):
    token = new_token(login(state))["token"]
    bad = {**REQ, "input": {"operations": [{"type": "set_not_null", "table": "iam.member", "column": "name"}]}}
    _, out = call(state, token, "previa_requisicao", {"requisicao": bad})
    assert out == {"ok": False, "errors": [out["errors"][0]]} and "NOT NULL" in out["errors"][0]


def test_corrigir_so_a_propria_e_com_previa(state):
    client = state
    token = new_token(login(client))["token"]
    _, p = call(client, token, "previa_requisicao", {"requisicao": REQ})
    _, created = call(client, token, "criar_requisicao", {"requisicao": REQ, "preview_id": p["preview_id"]})
    sql(client, "UPDATE requests SET status = 'rejected' WHERE id = %s", (created["id"],))
    fixed = {**REQ, "title": "Telefone em member (corrigido)"}
    _, p2 = call(client, token, "previa_requisicao", {"requisicao": fixed})
    _, out = call(client, token, "corrigir_requisicao", {"id": created["id"], "requisicao": fixed, "preview_id": p2["preview_id"]})
    assert out["title"] == "Telefone em member (corrigido)"

    other = client_as(client, 1002)
    other_token = new_token(other)["token"]
    _, p3 = call(client, other_token, "previa_requisicao", {"requisicao": fixed})
    is_error, text = call(client, other_token, "corrigir_requisicao",
                          {"id": created["id"], "requisicao": fixed, "preview_id": p3["preview_id"]})
    assert is_error and "Só quem pediu" in text


def test_usuario_desativado_perde_o_mcp(client):
    token = new_token(login(client))["token"]
    sql(client, "UPDATE users SET is_active = false WHERE github_id = 1001")
    try:
        is_error, text = call(client, token, "listar_escopos")
        assert is_error and "desativado" in text
    finally:
        sql(client, "UPDATE users SET is_active = true WHERE github_id = 1001")
