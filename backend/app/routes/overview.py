"""A home (`GET /overview`) e as contagens por status (`GET /requests/counts`, para a lista e o menu)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from psycopg import Connection

from .. import overview
from ..auth import current_user
from ..db import get_conn
from .deployments import list_target_databases

router = APIRouter(tags=["overview"])


@router.get("/overview")
def get_overview(user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return overview.build(conn, user, list_target_databases(user=user, conn=conn)["items"])


@router.get("/requests/counts")
def request_counts(mine: bool = False, user=Depends(current_user), conn: Connection = Depends(get_conn, scope="function")):
    return {"counts": overview.counts(conn, user["id"] if mine else None)}
