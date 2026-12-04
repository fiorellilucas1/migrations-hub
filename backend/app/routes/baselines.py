"""Baselines (versão 0) por escopo: GET /baselines (histórico) e POST /baselines/{escopo} (DBA registra ou troca).

O arquivo vai para a `main` do repositório de changelogs (`baselines/<escopo>.sql`) e o commit fica em
`hub.baselines`. Ver app/baselines.py.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from psycopg import Connection
from pydantic import BaseModel, Field

from .. import baselines
from ..auth import current_user
from ..db import get_conn
from ..generation import SCOPE
from ..git import GitError
from .review import require_dba

router = APIRouter(prefix="/baselines", tags=["baselines"])


class BaselineCreate(BaseModel):
    sql: str = Field(min_length=1)


@router.get("")
def list_baselines(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """Do registro mais novo para o mais antigo. A que vale para um escopo é a mais recente dele (ou da whitelabel)."""
    return {"items": baselines.history(conn)}


@router.post("/{scope}", status_code=201)
def set_baseline(body: BaselineCreate, request: Request, scope: str = Path(pattern=SCOPE.pattern),
                 user=Depends(require_dba), conn: Connection = Depends(get_conn, scope="function")):
    """Registra ou troca a baseline do escopo: dump só de schema, em SQL puro (pg_dump --schema-only -Fp)."""
    try:
        return baselines.register(conn, request.app.state.git, scope=scope, content=body.sql, user=user)
    except baselines.BaselineError as e:
        raise HTTPException(400, str(e))
    except GitError as e:
        raise HTTPException(502, f"Falha no Git; nada foi gravado. Tente de novo. ({e})")
