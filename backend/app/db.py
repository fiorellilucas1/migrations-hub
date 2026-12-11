"""Acesso ao banco do hub: pool do psycopg 3 e SQL puro."""
from __future__ import annotations

from collections.abc import Iterator

import psycopg
from fastapi import Request
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def make_pool(database_url: str) -> ConnectionPool:
    return ConnectionPool(
        database_url,
        min_size=1,
        max_size=15,
        kwargs=CONN_KWARGS,
        open=True,
    )


CONN_KWARGS = {"row_factory": dict_row, "options": "-c search_path=hub"}


def own_connection(database_url: str) -> Connection:
    """Uma conexão fora do pool, para o que precisa gravar à parte durante uma requisição HTTP (que já segura uma
    conexão do pool). Pegar uma segunda conexão do mesmo pool trava quando várias requisições fazem isso juntas: todas
    seguram uma e esperam a outra. Use com `with`: commit no fim, rollback se der erro, e fecha."""
    return psycopg.connect(database_url, **CONN_KWARGS)


def get_conn(request: Request) -> Iterator[Connection]:
    """Uma conexão por requisição HTTP, numa transação: commit no fim, rollback se der erro.

    Use sempre com `Depends(get_conn, scope="function")`: o commit acontece quando a rota termina,
    antes da resposta sair. No escopo padrão ("request"), o FastAPI só fecha a dependência depois de
    mandar a resposta, e uma leitura logo em seguida (o front faz isso) podia ver o dado antigo.
    """
    pool: ConnectionPool = request.app.state.pool
    with pool.connection() as conn:
        yield conn
