"""Loop do checker.   python -m app.checker"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from .. import heartbeat, scaler
from ..db import CONN_OPTIONS
from ..git import make_provider
from .run import (CheckerConfig, cleanup_leftovers, recover_interrupted, refresh_scope_schema, run_check_one,
                  waiting)

log = logging.getLogger("hub.checker")


def main() -> None:
    scaler.setup_logging()
    slot = scaler.slot()
    poll = float(os.environ.get("HUB_POLL_SECONDS", "2"))
    cfg = CheckerConfig.from_env()
    provider = make_provider()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options=CONN_OPTIONS) as hub:
        if slot:   # instância extra: só a fila de checks, e sai quando ela esvazia
            log.info("checker extra iniciado")
            heartbeat.start("checker", slot=slot)
            scaler.run_extra(lambda: run_check_one(hub, provider, cfg), poll)
            return
        # Checks que ficaram `running` porque um checker caiu no meio viram `error`; os de outro checker vivo, não.
        if n := recover_interrupted(hub):
            log.warning("%s check(s) interrompido(s) marcados como error", n)
        cleanup_leftovers(cfg, hub)
        log.info("checker iniciado (baseline %s)", cfg.baseline_path)
        heartbeat.start("checker")

        def recover(conn: psycopg.Connection) -> None:
            recover_interrupted(conn)
            cleanup_leftovers(cfg, conn)

        scaler.Scaler("app.checker", scaler.limit_from_env("HUB_CHECKER_MAX", 4), waiting, recover).start()
        while True:
            try:
                # Com a fila de checks vazia, atualiza o estado do schema de um escopo por volta.
                worked = run_check_one(hub, provider, cfg) or refresh_scope_schema(cfg, hub, provider)
            except Exception:
                log.exception("erro inesperado no checker")
                worked = False
            if not worked:
                heartbeat.idle()
                time.sleep(poll)


if __name__ == "__main__":
    main()
