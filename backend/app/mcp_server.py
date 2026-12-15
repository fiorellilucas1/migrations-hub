"""Servidor MCP do hub (integração com IA), em `/api/v1/mcp` (HTTP streamable, sem sessão).

Um cliente MCP (Claude Code, Cursor...) manda o token pessoal em `Authorization: Bearer hub_...` e usa as
ferramentas abaixo para entender o schema e abrir requisições no nome de quem é dono do token. As ferramentas
chamam as mesmas funções das rotas da API, com as mesmas permissões. A IA não aprova, não fecha versão, não faz
deploy e não toca em banco: a requisição criada aqui segue o fluxo normal (checks, DBA, versão, deploy).

Prévia obrigatória: `criar_requisicao` e `corrigir_requisicao` só aceitam a requisição com o `preview_id` que
`previa_requisicao` devolveu para exatamente o mesmo conteúdo, sem erros. Assim a prévia vale em qualquer
cliente, não só onde a skill pede.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import anyio
from fastapi import FastAPI, HTTPException
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.fastmcp.server import StreamableHTTPASGIApp
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from . import standards, tokens
from .routes import jira as jira_routes
from .routes import requests as req_routes
from .routes.scopes import list_scopes, schema_tree
from .schemas import RequestCreate, RequestUpdate

PATH = "/api/v1/mcp"
MAX_MATCHES = 30

INSTRUCTIONS = """Hub de migrations da FENG: pedidos de mudança de schema de banco (Postgres) viram requisições
que passam por checks automáticos, aprovação de um DBA (que já a põe na versão da demanda), fechamento da versão e deploy. Você abre e corrige requisições no nome do
usuário; não aprova nem faz deploy.

Fluxo: listar_escopos → descrever_schema (busca e tabela) → montar a requisição no modo guiado (operações) →
previa_requisicao → mostrar o resumo e pedir confirmação ao usuário → criar_requisicao com o preview_id.
Prefira o modo guiado; use o modo SQL só quando nenhuma operação guiada serve (drop, mudar tipo, view, função).

Demanda do Jira (obrigatória quando o Jira está ligado no hub): toda requisição nova vem de uma demanda. Peça ao
usuário a chave (ex.: DB-312) ou o link da demanda e mande em `jira_issue`; a prévia mostra o título que está no Jira
para ele confirmar. Não invente nem deduza a chave: só a que o usuário disser."""


def preview_id(secret: str, user_id: int, body: RequestCreate) -> str:
    canonical = json.dumps(body.model_dump(mode="json", exclude_none=True), sort_keys=True, ensure_ascii=False)
    return hmac.new(secret.encode(), f"mcp-preview|{user_id}|{canonical}".encode(), hashlib.sha256).hexdigest()[:32]


def _summary(app: FastAPI, detail: dict[str, Any]) -> dict[str, Any]:
    """Resumo da requisição para a IA: status, erro de geração, último check e decisões."""
    base = app.state.settings.public_url
    out = {"id": detail["id"], "title": detail["title"], "scope": detail["scope"], "mode": detail["mode"],
           "status": detail["status"], "url": f"{base}/requests/{detail['id']}"}
    if detail.get("jira"):
        key = detail["jira"]["key"]
        out["jira"] = {"key": key, "summary": detail["jira"]["summary"], "url": jira_routes.issue_url(app, key)}
    if detail.get("generation_error"):
        out["generation_error"] = detail["generation_error"]
    migrations = detail.get("migrations") or []
    if migrations:
        last = migrations[0]
        runs = last.get("check_runs") or []
        if runs:  # a rodada mais recente: um check por banco
            batch = [r for r in runs if r.get("batch") == runs[0].get("batch")]
            out["last_check"] = {"status": last.get("latest_check_status") or runs[0]["status"], "failed_steps": [
                {"database": r.get("scope"), "name": s.get("name"), "detail": s.get("detail")}
                for r in batch for s in (r.get("result") or {}).get("steps", []) if s.get("status") == "failed"]}
        out["decisions"] = [{"decision": d["decision"], "reason": d.get("reason"), "origin": d.get("origin")}
                            for d in last.get("decisions") or []]
    return out


def build(app: FastAPI) -> FastMCP:
    """O servidor MCP, ligado ao app (pool, configurações). Um por app: o session manager só roda uma vez."""
    mcp = FastMCP("hub-migrations", instructions=INSTRUCTIONS, stateless_http=True, json_response=True,
                  streamable_http_path=PATH,
                  # O cliente vem por proxy (nginx, ngrok) com outro Host; o token é a proteção.
                  transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    def run(ctx: Context, fn):
        """Autentica pelo token da chamada e roda `fn(conn, user)` numa transação (em thread: psycopg síncrono)."""
        request = ctx.request_context.request
        token = tokens.bearer(request.headers.get("authorization") if request is not None else None)

        def work():
            with app.state.pool.connection() as conn:
                try:
                    user = tokens.user_for(conn, app.state, token)
                except tokens.TokenError as e:
                    raise ToolError(str(e)) from e
                try:
                    return fn(conn, user)
                except HTTPException as e:
                    conn.rollback()
                    raise ToolError(str(e.detail)) from e
        return anyio.to_thread.run_sync(work)

    def writer(user: dict[str, Any]) -> None:
        if user["role"] == "viewer" or not user["can_create"]:
            raise ToolError("Seu usuário no hub não tem permissão para criar ou corrigir requisições (can_create).")

    @mcp.tool()
    async def listar_escopos(ctx: Context) -> dict:
        """Escopos do hub: `whitelabel` (vale para todos os clientes) e um por cliente (ex.: flamengo). O ambiente não
        é escopo: a versão vai de dev para prod pelo deploy. `schema_ready`
        diz se o schema do escopo já foi lido (sem ele, descrever_schema e a prévia do modo guiado não funcionam)."""
        return await run(ctx, lambda conn, user: list_scopes(user=user, conn=conn))

    @mcp.tool()
    async def descrever_schema(ctx: Context, escopo: str, busca: str | None = None, tabela: str | None = None) -> dict:
        """Schema atual do escopo (baseline + migrations já mergeadas).

        - sem `busca` nem `tabela`: os schemas e quantas tabelas cada um tem;
        - `busca` (ex.: "member", "email"): até 30 tabelas cujo nome ou alguma coluna contém o texto, com as
          colunas que bateram;
        - `tabela` ("schema.tabela"): colunas (tipo, nulo, default, PK), índices e chaves estrangeiras.
        Sempre confira a tabela antes de montar operações nela."""
        def fn(conn, user):
            row = conn.execute("SELECT * FROM scope_schema WHERE scope = %s", (escopo,)).fetchone()
            if row is None:
                raise ToolError(f"O schema do escopo {escopo} ainda não foi lido (ou o escopo não existe). "
                                "Use listar_escopos.")
            tree = schema_tree(row["columns"], row["objects"])
            out: dict[str, Any] = {"escopo": escopo, "main_version": row["main_version"]}
            if tabela:
                sname, _, tname = tabela.partition(".")
                for s in tree:
                    for t in s["tables"]:
                        if s["name"] == sname and t["name"] == tname:
                            return {**out, "tabela": f"{sname}.{tname}", **t}
                raise ToolError(f"Tabela {tabela} não existe no escopo {escopo}. Use descrever_schema com busca.")
            if busca:
                q = busca.lower()
                hits = []
                for s in tree:
                    for t in s["tables"]:
                        cols = [c["name"] for c in t["columns"] if q in c["name"].lower()]
                        if q in t["name"].lower() or cols:
                            hits.append({"tabela": f"{s['name']}.{t['name']}", "colunas_que_batem": cols})
                return {**out, "busca": busca, "tabelas": hits[:MAX_MATCHES], "total": len(hits)}
            return {**out, "schemas": [{"schema": s["name"], "tabelas": len(s["tables"]),
                                        "sequencias": len(s["sequences"])} for s in tree]}
        return await run(ctx, fn)

    @mcp.tool()
    async def previa_requisicao(ctx: Context, requisicao: RequestCreate) -> dict:
        """Gera o arquivo (changeset do Liquibase) da requisição sem gravar nada e devolve os erros, se houver.
        Sem erros, devolve o `preview_id` que criar_requisicao/corrigir_requisicao exigem para este conteúdo.
        `padroes` traz o que está fora dos padrões do time: `error` reprova no check (corrija antes de criar);
        `warning` vai para o DBA como aviso (mostre ao usuário).
        Mostre ao usuário o resumo das operações e peça confirmação antes de criar."""
        def fn(conn, user):
            out = req_routes.preview(conn, user, requisicao)
            if out["errors"]:
                return {"ok": False, "errors": out["errors"]}
            res = {"ok": True, "preview_id": preview_id(app.state.settings.session_secret, user["id"], requisicao),
                   "file": out["file"]}
            inp = requisicao.input.model_dump()
            found = standards.review(conn, sql=inp.get("sql"), operations=inp.get("operations"))
            res["padroes"] = [{"level": f["level"], "message": f["message"]} for f in found["findings"]]
            if found["error"]:
                res["padroes_erro"] = found["error"]
            # confere a demanda já na prévia e mostra para o usuário confirmar (obrigatória com o Jira ligado)
            issue = req_routes.jira_link(app, user, requisicao.jira_issue, creating=True)
            if issue:
                res["jira"] = {k: issue[k] for k in ("key", "summary", "status", "project", "url")}
            return res
        return await run(ctx, fn)

    def check_preview(user: dict[str, Any], body: RequestCreate, pid: str) -> None:
        if not hmac.compare_digest(pid or "", preview_id(app.state.settings.session_secret, user["id"], body)):
            raise ToolError("preview_id não confere com esta requisição. Rode previa_requisicao com exatamente este "
                            "conteúdo e use o preview_id que ela devolver.")

    @mcp.tool()
    async def criar_requisicao(ctx: Context, requisicao: RequestCreate, preview_id: str) -> dict:
        """Cria a requisição no nome do usuário, marcada como criada via IA. Exige o `preview_id` da prévia deste
        mesmo conteúdo. Depois de criada, a requisição vai para os checks e para a fila do DBA."""
        def fn(conn, user):
            writer(user)
            check_preview(user, requisicao, preview_id)
            issue = req_routes.jira_link(app, user, requisicao.jira_issue, creating=True)
            return _summary(app, req_routes.create(conn, user, requisicao, via="mcp", jira_issue=issue))
        return await run(ctx, fn)

    @mcp.tool()
    async def corrigir_requisicao(ctx: Context, id: int, requisicao: RequestCreate, preview_id: str) -> dict:
        """Corrige uma requisição sua (por exemplo, depois de reprovada pelo DBA ou pelos checks): manda a
        requisição inteira já corrigida (título, escopo, modo igual ao original e entrada). Exige o `preview_id`
        da prévia deste conteúdo. Corrigir uma aprovada gera commit novo e a aprovação deixa de valer."""
        def fn(conn, user):
            writer(user)
            check_preview(user, requisicao, preview_id)
            current = req_routes._load(conn, id)
            if current["mode"] != requisicao.mode:
                raise ToolError(f"A requisição {id} é do modo {current['mode']}; o modo não muda na correção.")
            fields = {"title": requisicao.title, "scope": requisicao.scope, "input": requisicao.input}
            issue = None
            if requisicao.jira_issue:  # sem jira_issue, a demanda que já está vinculada continua
                fields["jira_issue"] = requisicao.jira_issue
                issue = jira_routes.issue_for_link(app, user["id"], requisicao.jira_issue)
            body = RequestUpdate(**fields)
            return _summary(app, req_routes.update(conn, user, id, body, jira_issue=issue))
        return await run(ctx, fn)

    @mcp.tool()
    async def status_requisicao(ctx: Context, id: int) -> dict:
        """Status de uma requisição: geração, último check (passos que falharam) e decisões do DBA, com o link."""
        return await run(ctx, lambda conn, user: _summary(app, req_routes._detail(conn, req_routes._load(conn, id))))

    @mcp.tool()
    async def minhas_requisicoes(ctx: Context, limite: int = 10) -> dict:
        """As requisições do usuário, da mais recente para a mais antiga (id, título, escopo, status, link)."""
        def fn(conn, user):
            rows = conn.execute(req_routes.REQUEST_SELECT + " WHERE r.requester_id = %s ORDER BY r.id DESC LIMIT %s",
                                (user["id"], max(1, min(limite, 50)))).fetchall()
            base = app.state.settings.public_url
            return {"items": [{"id": r["id"], "title": r["title"], "scope": r["scope"], "status": r["status"],
                               "created_via": r["created_via"], "url": f"{base}/requests/{r['id']}"} for r in rows]}
        return await run(ctx, fn)

    return mcp


class Endpoint:
    """A rota `/api/v1/mcp`: recusa sem token (401, com a dica de onde gerar) e passa o resto ao MCP do app."""

    def __init__(self, app: FastAPI):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        if tokens.bearer(headers.get("authorization")) is None:
            response = JSONResponse({"error": "Falta o token do hub (Authorization: Bearer hub_...). "
                                              "Gere um no hub, em Integrar ao Claude."}, status_code=401,
                                    headers={"WWW-Authenticate": 'Bearer realm="hub-migrations"'})
            await response(scope, receive, send)
            return
        await StreamableHTTPASGIApp(self.app.state.mcp.session_manager)(scope, receive, send)
