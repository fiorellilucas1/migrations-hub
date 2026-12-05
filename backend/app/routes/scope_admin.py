"""Cadastro dos escopos (tela de Gestão, aba Escopos). Só gestor (`can_manage_users`).

O gestor cadastra o escopo (`whitelabel` ou um cliente) com a v0 dele, num passo só, e depois os bancos do escopo
(app/routes/target_admin.py). A v0 é fixa: não há como trocar (ver app/baselines.py).

- `GET /admin/scopes`: os escopos, com a v0 de cada um e quantos bancos ativos ele tem.
- `POST /admin/scopes` `{name, sql}`: cadastra o escopo e registra a v0 (`baselines/<escopo>.sql` na `main`).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg import Connection
from pydantic import BaseModel, Field

from .. import baselines
from ..auth import require_manager
from ..db import get_conn
from ..git import GitError

router = APIRouter(prefix="/admin/scopes", tags=["scope-admin"])


class ScopeCreate(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9_-]+$", min_length=1, max_length=40)
    sql: str = Field(min_length=1)


def _out(conn: Connection, name: str) -> dict:
    row = conn.execute(
        """SELECT s.name, s.created_at, u.github_login AS created_by,
                  (SELECT count(*) FROM target_databases t WHERE t.client = s.name AND t.is_active) AS databases
           FROM scopes s LEFT JOIN users u ON u.id = s.created_by WHERE s.name = %s""", (name,)).fetchone()
    row["v0"] = baselines.current(conn, name)
    return row


@router.get("")
def list_scopes(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    """`whitelabel` primeiro e depois os clientes."""
    names = [r["name"] for r in conn.execute("SELECT name FROM scopes ORDER BY name <> 'whitelabel', name").fetchall()]
    return {"items": [_out(conn, n) for n in names]}


@router.post("", status_code=201)
def create_scope(body: ScopeCreate, request: Request, user=Depends(require_manager),
                 conn: Connection = Depends(get_conn, scope="function")):
    """Cadastra o escopo e a v0 dele. 409 se o escopo já existe; 400 se o arquivo não serve; 502 se o Git falhou
    (nada fica gravado)."""
    if conn.execute("SELECT 1 FROM scopes WHERE name = %s", (body.name,)).fetchone():
        raise HTTPException(409, f"O escopo {body.name} já existe.")
    conn.execute("INSERT INTO scopes (name, created_by) VALUES (%s, %s)", (body.name, user["id"]))
    try:
        baselines.register(conn, request.app.state.git, scope=body.name, content=body.sql, user=user)
    except baselines.BaselineFixed as e:
        raise HTTPException(409, str(e))
    except baselines.BaselineError as e:
        raise HTTPException(400, str(e))
    except GitError as e:
        raise HTTPException(502, f"Não deu para gravar a v0 no repositório de changelogs: {e}")
    return _out(conn, body.name)
