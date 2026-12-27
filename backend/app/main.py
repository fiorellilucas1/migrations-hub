"""API do hub de migrations. Contrato: api/openapi.yaml."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from starlette.routing import Route

from . import auth, mcp_server, org_check
from .db import make_pool
from .git import make_provider
from .routes import alerts, baselines, deployments, discord, drift, jira, lint, local_envs, me, overview, scope_admin, status, target_admin, requests, releases, review, scopes, tokens, tree, users, versions
from .settings import load_settings

PROBLEM = "application/problem+json"

# Logs do próprio hub (hub.*: login, "entrar como", reconferência da org) no log do container.
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def _problem(status: int, title: str, detail: str | None = None, errors: list | None = None) -> JSONResponse:
    body = {"type": "about:blank", "title": title, "status": status}
    if detail:
        body["detail"] = detail
    if errors:
        body["errors"] = errors
    return JSONResponse(body, status_code=status, media_type=PROBLEM)


TITLES = {400: "Requisição inválida", 401: "Não autenticado", 403: "Sem permissão", 404: "Não encontrado",
          409: "Conflito", 500: "Erro interno", 501: "Não implementado", 502: "Falha num serviço externo",
          503: "Indisponível"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.settings = load_settings()
    app.state.org_checker = org_check.make_checker(app.state.settings)  # só no modo github
    app.state.pool = make_pool(app.state.settings.database_url)
    app.state.git = make_provider()  # o merge (POST /requests/{id}/merge) escreve na main
    # Servidor MCP (integração com IA): um por subida do app, porque o session manager só roda uma vez.
    app.state.mcp = mcp_server.build(app)
    app.state.mcp.streamable_http_app()  # cria o session manager
    async with app.state.mcp.session_manager.run():
        yield
    app.state.pool.close()
    if getattr(app.state, "discord_http", None) is not None:  # criado na primeira chamada ao Discord (routes/alerts.py)
        app.state.discord_http.close()
    if getattr(app.state, "jira_http", None) is not None:  # criado na primeira chamada ao Jira (routes/jira.py)
        app.state.jira_http.close()


def create_app() -> FastAPI:
    app = FastAPI(title="Hub de migrations", version="0.1.0", lifespan=lifespan)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return _problem(exc.status_code, TITLES.get(exc.status_code, "Erro"), str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(p) for p in e["loc"] if p != "body"), "message": e["msg"].removeprefix("Value error, ")}
                  for e in exc.errors()]
        return _problem(400, TITLES[400], "Campo faltando ou inválido.", errors)

    api = APIRouter(prefix="/api/v1")
    api.include_router(auth.router)
    api.include_router(me.router)
    api.include_router(discord.router)
    api.include_router(users.router)
    api.include_router(alerts.router)
    api.include_router(lint.router)
    api.include_router(jira.router)
    api.include_router(jira.me_router)
    api.include_router(status.router)
    api.include_router(overview.router)   # antes de requests: /requests/counts não é um /requests/{id}
    api.include_router(requests.router)
    api.include_router(review.router)
    api.include_router(versions.router)
    api.include_router(releases.router)
    api.include_router(deployments.router)
    api.include_router(drift.router)
    api.include_router(tree.router)
    api.include_router(scopes.router)
    api.include_router(tokens.router)
    api.include_router(local_envs.router)
    api.include_router(baselines.router)
    api.include_router(scope_admin.router)
    api.include_router(target_admin.router)
    app.include_router(api)
    app.router.routes.append(Route(mcp_server.PATH, endpoint=mcp_server.Endpoint(app)))
    return app


app = create_app()
