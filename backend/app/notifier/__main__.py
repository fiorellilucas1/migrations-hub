import logging
import os
import time

import psycopg
from psycopg.rows import dict_row

from .discord_api import Discord
from .run import NotifierConfig, remind, send_one

log = logging.getLogger("hub.notifier")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = NotifierConfig.from_env()
    if not cfg.bot_token:
        log.warning("HUB_DISCORD_BOT_TOKEN vazio: notifier desligado, nenhum aviso vai para o Discord")
        while True:  # parado de propósito: sair faria o compose reiniciar o serviço em loop
            time.sleep(3600)
    discord = Discord(cfg.bot_token)
    last_reminder_check = 0.0
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options="-c search_path=hub") as conn:
        log.info("notifier iniciado (canal %s, lembrete com %sh úteis)", cfg.channel_id or "-", cfg.stale_hours)
        while True:
            try:
                worked = send_one(conn, discord, cfg)
                if time.monotonic() - last_reminder_check >= cfg.reminder_check_minutes * 60:
                    last_reminder_check = time.monotonic()
                    remind(conn, discord, cfg)
            except Exception:
                log.exception("erro inesperado no notifier")
                worked = False
            if not worked:
                time.sleep(cfg.poll_seconds)


if __name__ == "__main__":
    main()
