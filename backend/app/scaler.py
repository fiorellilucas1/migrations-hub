"""Scaling pela fila: quando o checker (ou o deployer) não dá conta, ele sobe cópias de si mesmo.

A instância principal, a que o contêiner roda, liga uma thread que olha a fila a cada `CHECK_SECONDS`. Trabalho parado
há mais de `HUB_SCALE_WAIT_SECONDS` quer dizer que ninguém deu conta dele: ela sobe uma instância extra para cada um,
até o limite do serviço (`HUB_CHECKER_MAX`, `HUB_DEPLOYER_MAX`, contando a principal). Limite 1 desliga o scaling.

A extra é outro processo, no mesmo contêiner, com o mesmo laço de fila (`SKIP LOCKED`: ninguém pega o mesmo trabalho).
Ela sai sozinha depois de `HUB_SCALE_IDLE_SECONDS` sem nada para fazer, então descer nunca corta um trabalho no meio.
O que é uma vez só por contêiner (recuperar os interrompidos, o estado do schema, o drift) fica com a principal.

Se uma extra cai no meio de um trabalho, a principal o recupera na hora, com as mesmas regras da subida.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from . import heartbeat
from .db import CONN_OPTIONS

log = logging.getLogger("hub.scaler")

CHECK_SECONDS = 5.0     # de quanto em quanto tempo a principal olha a fila
CRASH_REST_SECONDS = 60.0  # uma extra que caiu deixa a vaga descansar, para não subir e cair sem parar
SLOT_ENV = "HUB_SCALE_SLOT"


def slot() -> int | None:
    """O número desta instância extra (2, 3...), ou None se ela é a principal."""
    value = os.environ.get(SLOT_ENV)
    return int(value) if value else None


def setup_logging() -> None:
    n = slot()
    mark = f" [{n}]" if n else ""
    logging.basicConfig(level=logging.INFO, format=f"%(asctime)s %(levelname)s %(name)s{mark}: %(message)s")


def limit_from_env(name: str, default: int) -> int:
    return max(1, int(os.environ.get(name) or default))


class Scaler:
    """`waiting(conn, seconds)`: quantos trabalhos prontos esperam há mais de `seconds`. `recover(conn)`: fecha o que
    uma extra que caiu deixou no meio."""

    def __init__(self, module: str, limit: int, waiting: Callable[[Connection, float], int],
                 recover: Callable[[Connection], object], *, command: list[str] | None = None,
                 dsn: str | None = None, wait_seconds: float | None = None) -> None:
        self.limit, self.waiting, self.recover = limit, waiting, recover
        self.command = command or [sys.executable, "-m", module]
        self.dsn = dsn or os.environ["HUB_DATABASE_URL"]
        self.wait_seconds = (float(os.environ.get("HUB_SCALE_WAIT_SECONDS", "10")) if wait_seconds is None
                             else wait_seconds)
        self.extras: dict[int, subprocess.Popen] = {}
        self._rest_until: dict[int, float] = {}
        self._recover_pending = False

    def start(self) -> "Scaler":
        if self.limit > 1:
            threading.Thread(target=self._run, name="scaler", daemon=True).start()
            log.info("scaling ligado: até %s instâncias, com trabalho parado há mais de %ss", self.limit,
                     self.wait_seconds)
        return self

    def tick(self, conn: Connection) -> None:
        """Uma olhada: recolhe as extras que saíram, recupera o que uma queda deixou e sobe as que faltam."""
        for n, p in list(self.extras.items()):
            code = p.poll()
            if code is None:
                continue
            del self.extras[n]
            if code == 0:
                log.info("instância %s saiu: a fila esvaziou", n)
            else:
                log.warning("instância %s caiu (código %s)", n, code)
                self._rest_until[n] = time.monotonic() + CRASH_REST_SECONDS
                self._recover_pending = True
        if self._recover_pending:
            self.recover(conn)
            self._recover_pending = False    # só depois de dar certo: com o banco fora, tenta na próxima olhada

        free = [n for n in range(2, self.limit + 1)
                if n not in self.extras and self._rest_until.get(n, 0.0) <= time.monotonic()]
        if not free:
            return
        waiting = self.waiting(conn, self.wait_seconds)
        for n in free[:waiting]:
            self.extras[n] = subprocess.Popen(self.command, env={**os.environ, SLOT_ENV: str(n)})
            log.info("fila atrasada (%s esperando): subiu a instância %s", waiting, n)

    def _run(self) -> None:
        conn: Connection | None = None
        while True:
            try:
                if conn is None or conn.closed:
                    conn = psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row, options=CONN_OPTIONS)
                self.tick(conn)
            except Exception:
                log.exception("erro inesperado no scaling")   # nunca derruba a principal
            time.sleep(CHECK_SECONDS)


def run_extra(work: Callable[[], bool], poll: float, idle_seconds: float | None = None) -> None:
    """O laço de uma instância extra: trabalha enquanto há fila e volta quando ela fica vazia por `idle_seconds`."""
    limit = float(os.environ.get("HUB_SCALE_IDLE_SECONDS", "60")) if idle_seconds is None else idle_seconds
    last = time.monotonic()
    while time.monotonic() - last < limit:
        try:
            worked = work()
        except Exception:
            log.exception("erro inesperado na instância extra")
            worked = False
        if worked:
            last = time.monotonic()
        else:
            heartbeat.idle()
            time.sleep(poll)
    heartbeat.leave()
