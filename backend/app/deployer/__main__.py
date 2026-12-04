"""Loop do deployer.   python -m app.deployer"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from ..git import make_provider
from .baseline import capture_one
from .run import DeployerConfig, deploy_one, recover_interrupted

log = logging.getLogger("hub.deployer")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    poll = float(os.environ.get("HUB_WORKER_POLL_SECONDS", "2"))
    cfg = DeployerConfig.from_env()
    provider = make_provider()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options="-c search_path=hub") as hub:
        if n := recover_interrupted(hub):
            log.warning("%s deploy(s) interrompido(s) marcados como failed", n)
        log.info("deployer iniciado (timeout %ss)", cfg.timeout)
        while True:
            try:
                # Deploys primeiro; com a fila vazia, a v0 dos bancos cadastrados que pediram
                worked = deploy_one(hub, provider, cfg) or capture_one(hub, provider, cfg.timeout)
            except Exception:
                log.exception("erro inesperado no deployer")
                worked = False
            if not worked:
                time.sleep(poll)


if __name__ == "__main__":
    main()
