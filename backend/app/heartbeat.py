"""Sinal de vida dos processos para a tela Status (`hub.process_heartbeats`).

Cada processo (checker, publisher, deployer, notifier) chama `start(service)` uma vez. Uma thread com conexão própria grava
a cada `HUB_HEARTBEAT_SECONDS` (padrão 5) quem ele é e o que está fazendo, então o sinal continua durante um passo
longo (um `liquibase update` de minutos). O loop do processo conta o que pegou com `doing(...)`, e a mudança vai para o
banco na hora. Se o processo morre ou trava a ponto de a thread parar, o sinal envelhece e a tela mostra "sem sinal".

O sinal nunca derruba o processo: erro de banco só vai para o log e a thread tenta de novo na volta seguinte.
"""
from __future__ import annotations

import logging
import os
import socket
import threading
from datetime import datetime, timezone
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from .db import CONN_OPTIONS

log = logging.getLogger("hub.heartbeat")

UPSERT = """
    INSERT INTO process_heartbeats (service, instance, pid, started_at, seen_at, activity, activity_since, ref)
    VALUES (%(service)s, %(instance)s, %(pid)s, %(started_at)s, now(), %(activity)s, %(since)s, %(ref)s)
    ON CONFLICT (service, instance) DO UPDATE SET
        pid = excluded.pid, started_at = excluded.started_at, seen_at = now(),
        activity = excluded.activity, activity_since = excluded.activity_since, ref = excluded.ref
"""
# Cada contêiner recriado ganha outro hostname: o sinal de um contêiner que sumiu há mais de um dia sai na subida.
FORGET_OLD = "DELETE FROM process_heartbeats WHERE service = %s AND instance <> %s AND seen_at < now() - interval '1 day'"


class Heartbeat:
    def __init__(self, service: str, dsn: str, interval: float = 5.0, slot: int | None = None) -> None:
        self.service, self.dsn, self.interval = service, dsn, interval
        # Uma instância extra (app/scaler.py) roda no mesmo contêiner: `<hostname>/2`, `<hostname>/3`...
        self.instance = socket.gethostname() + (f"/{slot}" if slot else "")
        self.pid = os.getpid()
        self.started_at = datetime.now(timezone.utc)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._leaving = False
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {"activity": "idle", "since": self.started_at, "ref": {}}

    def doing(self, activity: str, **ref: Any) -> None:
        """O que o processo está fazendo agora. Mudou: grava na hora. Mesmo trabalho com outro passo também grava."""
        clean = {k: v for k, v in ref.items() if v is not None}
        with self._lock:
            if self._state["activity"] == activity and self._state["ref"] == clean:
                return
            # Só o passo mudou: o trabalho é o mesmo, e "desde quando" continua o do começo dele.
            same_job = (self._state["activity"] == activity
                        and {k: v for k, v in self._state["ref"].items() if k != "step"}
                        == {k: v for k, v in clean.items() if k != "step"})
            self._state = {"activity": activity, "ref": clean,
                           "since": self._state["since"] if same_job else datetime.now(timezone.utc)}
        self._wake.set()

    def step(self, step: str) -> None:
        """Só o passo do trabalho de agora (o publisher conta arquivo, Git e check)."""
        with self._lock:
            ref = {**self._state["ref"], "step": step}
            activity = self._state["activity"]
        self.doing(activity, **ref)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {"activity": self._state["activity"], "since": self._state["since"], "ref": dict(self._state["ref"])}

    def start(self) -> "Heartbeat":
        self._thread = threading.Thread(target=self._run, name=f"heartbeat-{self.service}", daemon=True)
        self._thread.start()
        return self

    def _write(self, conn: psycopg.Connection) -> None:
        s = self.snapshot()
        conn.execute(UPSERT, {"service": self.service, "instance": self.instance, "pid": self.pid,
                              "started_at": self.started_at, "activity": s["activity"], "since": s["since"],
                              "ref": Jsonb(s["ref"])})

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def leave(self) -> None:
        """A instância extra terminou porque a fila esvaziou: apaga o sinal dela, para não parecer que caiu."""
        self._leaving = True
        self.stop()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        conn: psycopg.Connection | None = None
        forgot = False
        while not self._stop.is_set():
            try:
                if conn is None or conn.closed:
                    conn = psycopg.connect(self.dsn, autocommit=True, options=CONN_OPTIONS)
                self._write(conn)
                if not forgot:
                    conn.execute(FORGET_OLD, (self.service, self.instance))
                    forgot = True
            except Exception as e:  # o sinal nunca derruba o processo
                log.warning("sinal de vida não gravado: %s", e)
                try:
                    if conn is not None:
                        conn.close()
                except Exception:
                    pass
                conn = None
            self._wake.wait(self.interval)
            self._wake.clear()
        if conn is not None:
            if self._leaving:
                try:
                    conn.execute("DELETE FROM process_heartbeats WHERE service = %s AND instance = %s",
                                 (self.service, self.instance))
                except Exception as e:
                    log.warning("sinal de vida não apagado: %s", e)
            conn.close()


_current: Heartbeat | None = None


def start(service: str, dsn: str | None = None, slot: int | None = None) -> Heartbeat:
    """Liga o sinal do processo. Chamado uma vez, no `main` de cada serviço."""
    global _current
    interval = float(os.environ.get("HUB_HEARTBEAT_SECONDS", "5"))
    _current = Heartbeat(service, dsn or os.environ["HUB_DATABASE_URL"], interval, slot).start()
    return _current


def doing(activity: str, **ref: Any) -> None:
    """Conta o que o processo pegou. Sem `start` (testes, scripts), não faz nada."""
    if _current is not None:
        _current.doing(activity, **ref)


def step(name: str) -> None:
    if _current is not None:
        _current.step(name)


def leave() -> None:
    if _current is not None:
        _current.leave()


def idle() -> None:
    doing("idle")
