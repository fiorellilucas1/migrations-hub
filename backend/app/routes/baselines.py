"""v0 por escopo: GET /baselines (as registradas). Registrar é no cadastro do escopo (POST /admin/scopes).

O arquivo vai para a `main` do repositório de changelogs (`baselines/<escopo>.sql`) e o commit fica em
`scope.baselines`. Ver app/baselines.py.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from psycopg import Connection

from .. import baselines
from ..auth import current_user
from ..db import get_conn

router = APIRouter(prefix="/baselines", tags=["baselines"])


@router.get("")
def list_baselines(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    """As v0 registradas, da mais nova para a mais antiga (uma por escopo)."""
    return {"items": baselines.history(conn)}
