"""Loop do runner de checks.   python -m app.runner"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from .. import heartbeat
from ..git import make_provider
from .run import RunnerConfig, cleanup_leftovers, recover_interrupted, refresh_scope_schema, run_check_one

log = logging.getLogger("hub.runner")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    poll = float(os.environ.get("HUB_WORKER_POLL_SECONDS", "2"))
    cfg = RunnerConfig.from_env()
    provider = make_provider()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options="-c search_path=hub") as hub:
        # Checks que ficaram `running` porque um runner caiu no meio viram `error`; os de outro runner vivo, não.
        if n := recover_interrupted(hub):
            log.warning("%s check(s) interrompido(s) marcados como error", n)
        cleanup_leftovers(cfg, hub)
        log.info("runner iniciado (baseline %s)", cfg.baseline_path)
        heartbeat.start("runner")
        while True:
            try:
                # Com a fila de checks vazia, atualiza o estado do schema de um escopo por volta.
                worked = run_check_one(hub, provider, cfg) or refresh_scope_schema(cfg, hub, provider)
            except Exception:
                log.exception("erro inesperado no runner")
                worked = False
            if not worked:
                heartbeat.idle()
                time.sleep(poll)


if __name__ == "__main__":
    main()
