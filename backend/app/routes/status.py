"""A tela Status (`GET /status`): o que cada processo do hub está fazendo agora. Só gestor."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from psycopg import Connection

from .. import status
from ..auth import require_manager
from ..db import get_conn

router = APIRouter(tags=["status"])


@router.get("/status")
def get_status(user=Depends(require_manager), conn: Connection = Depends(get_conn, scope="function")):
    return status.build(conn)
