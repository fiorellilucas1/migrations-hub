"""Loop do runner de checks.   python -m app.runner"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from .. import heartbeat
from ..git import make_provider
from .run import RunnerConfig, check_release_one, cleanup_leftovers, refresh_scope_schema, run_check_one

log = logging.getLogger("hub.runner")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    poll = float(os.environ.get("HUB_WORKER_POLL_SECONDS", "2"))
    cfg = RunnerConfig.from_env()
    provider = make_provider()
    cleanup_leftovers(cfg)
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options="-c search_path=hub") as hub:
        log.info("runner iniciado (baseline %s)", cfg.baseline_path)
        heartbeat.start("runner")
        while True:
            try:
                # Versão fechando primeiro (tem alguém esperando, e fechar enfileira novos checks); depois os checks;
                # com a fila vazia, atualiza o estado do schema de um escopo por volta.
                worked = (check_release_one(hub, provider, cfg) or run_check_one(hub, provider, cfg)
                          or refresh_scope_schema(cfg, hub, provider))
            except Exception:
                log.exception("erro inesperado no runner")
                worked = False
            if not worked:
                heartbeat.idle()
                time.sleep(poll)


if __name__ == "__main__":
    main()
