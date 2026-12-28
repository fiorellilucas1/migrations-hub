"""Loop do deployer.   python -m app.deployer"""
from __future__ import annotations

import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from .. import heartbeat
from ..db import CONN_OPTIONS
from ..git import make_provider
from . import drift_job
from .run import DeployerConfig, deploy_one, recover_interrupted

log = logging.getLogger("hub.deployer")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    poll = float(os.environ.get("HUB_POLL_SECONDS", "2"))
    cfg = DeployerConfig.from_env()
    provider = make_provider()
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options=CONN_OPTIONS) as hub:
        if n := recover_interrupted(hub):
            log.warning("%s deploy(s) interrompido(s) marcados como failed", n)
        rcfg = drift_job.checker_config()
        hours = drift_job.interval_hours()
        if rcfg is None:
            log.warning("drift desligado: sem HUB_CHECK_DB_PASSWORD (o esperado e a cópia ficam no check-db)")
        elif n := drift_job.recover_interrupted(hub):
            log.warning("%s comparação(ões) de drift interrompida(s) marcadas como error", n)
        log.info("deployer iniciado (timeout %ss, drift a cada %sh)", cfg.timeout, hours)
        heartbeat.start("deployer")
        next_enqueue = 0.0
        while True:
            try:
                worked = deploy_one(hub, provider, cfg)
                if not worked and rcfg is not None:   # drift só com a fila de deploys vazia
                    if time.monotonic() >= next_enqueue:
                        drift_job.enqueue_due(hub, hours)
                        next_enqueue = time.monotonic() + 60
                    worked = (drift_job.fix_one(hub, provider, rcfg, cfg.timeout, cfg.lock_timeout)
                              or drift_job.check_one(hub, provider, rcfg))
            except Exception:
                log.exception("erro inesperado no deployer")
                worked = False
            if not worked:
                heartbeat.idle()
                time.sleep(poll)


if __name__ == "__main__":
    main()
