import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from .. import heartbeat
from ..db import CONN_OPTIONS
from .discord_api import Discord
from .run import NotifierConfig, adopt_env, fan_out, remind, send_one

log = logging.getLogger("hub.notifier")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = NotifierConfig.from_env()
    heartbeat.start("notifier")
    if not cfg.bot_token:
        heartbeat.doing("disabled")
        log.warning("HUB_DISCORD_BOT_TOKEN vazio: notifier desligado, nenhum aviso vai para o Discord")
        while True:  # parado de propósito: sair faria o compose reiniciar o serviço em loop
            time.sleep(3600)
    discord = Discord(cfg.bot_token)
    last_reminder_check = float("-inf")  # o 1º lembrete sai já na subida (monotonic() é o uptime da máquina, não zero)
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options=CONN_OPTIONS) as conn:
        adopt_env(conn, cfg)
        log.info("notifier iniciado (canal do sistema %s)", cfg.channel_id or "-")
        while True:
            try:
                worked = fan_out(conn, cfg)
                worked = send_one(conn, discord, cfg) or worked
                if time.monotonic() - last_reminder_check >= cfg.reminder_check_minutes * 60:
                    last_reminder_check = time.monotonic()
                    remind(conn, cfg)
            except Exception:
                log.exception("erro inesperado no notifier")
                worked = False
            if worked:
                heartbeat.doing("notify")
            else:
                heartbeat.idle()
                time.sleep(cfg.poll_seconds)


if __name__ == "__main__":
    main()
