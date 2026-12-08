"""Laço do hub-notifier: manda as DMs de hub.notifications e o lembrete da Fila do DBA no canal."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from psycopg import Connection

from . import messages
from .business_hours import BusinessHours
from .discord_api import Discord, DiscordError, DmBlocked, RateLimited

log = logging.getLogger("hub.notifier")

MAX_ATTEMPTS = 8
DM_BLOCKED_WARN_EVERY = timedelta(days=1)


@dataclass(frozen=True)
class NotifierConfig:
    bot_token: str
    channel_id: str
    role_id: str
    public_url: str
    hours: BusinessHours
    stale_hours: float
    reminder_check_minutes: float
    poll_seconds: float

    @classmethod
    def from_env(cls) -> "NotifierConfig":
        e = os.environ.get
        return cls(
            bot_token=e("HUB_DISCORD_BOT_TOKEN", ""),
            channel_id=e("HUB_DISCORD_ALERT_CHANNEL_ID", ""),
            role_id=e("HUB_DISCORD_DBA_ROLE_ID", ""),
            public_url=e("HUB_PUBLIC_URL", "").rstrip("/"),
            hours=BusinessHours.parse(e("HUB_BUSINESS_HOURS", "09:00-18:00"), e("HUB_BUSINESS_DAYS", "1-5"),
                                      e("HUB_BUSINESS_TZ", "America/Sao_Paulo")),
            stale_hours=float(e("HUB_DBA_STALE_BUSINESS_HOURS", "6")),
            reminder_check_minutes=float(e("HUB_DBA_REMINDER_CHECK_MINUTES", "30")),
            poll_seconds=float(e("HUB_NOTIFIER_POLL_SECONDS", "5")),
        )


PICK = """
    SELECT n.id, n.event, n.payload, n.attempts, n.recipient_user_id,
           r.id AS request_id, r.title, r.scope,
           u.discord_user_id, u.discord_dm_blocked_warned_at, u.is_active
    FROM notifications n
    JOIN users u ON u.id = n.recipient_user_id
    JOIN requests r ON r.id = n.request_id
    WHERE n.status = 'pending' AND n.next_attempt_at <= now()
    ORDER BY n.next_attempt_at, n.id
    LIMIT 1
    FOR UPDATE OF n SKIP LOCKED
"""


def _finish(conn: Connection, nid: int, status: str, error: str | None = None) -> None:
    conn.execute("""UPDATE notifications SET status = %s, last_error = %s,
                    sent_at = CASE WHEN %s = 'sent' THEN now() END WHERE id = %s""", (status, error, status, nid))


def _warn_dm_blocked(conn: Connection, discord: Discord, cfg: NotifierConfig, row: dict, now: datetime) -> None:
    """Um aviso por dia no canal, sem o conteúdo da DM."""
    warned = row["discord_dm_blocked_warned_at"]
    if not cfg.channel_id or (warned is not None and now - warned < DM_BLOCKED_WARN_EVERY):
        return
    try:
        discord.send(cfg.channel_id, messages.dm_blocked(row["discord_user_id"], cfg.public_url))
    except (DiscordError, RateLimited) as e:
        log.warning("aviso de DM fechada no canal falhou: %s", e)
        return
    conn.execute("UPDATE users SET discord_dm_blocked_warned_at = now() WHERE id = %s", (row["recipient_user_id"],))


def send_one(conn: Connection, discord: Discord, cfg: NotifierConfig, now: datetime | None = None) -> bool:
    """Manda a próxima DM pendente. Devolve False se não há nenhuma pronta. `conn` em autocommit."""
    now = now or datetime.now(timezone.utc)
    with conn.transaction():
        row = conn.execute(PICK).fetchone()
        if row is None:
            return False
        if not row["is_active"] or not row["discord_user_id"]:
            _finish(conn, row["id"], "skipped", "sem Discord vinculado ou usuário inativo")
            return True
        by = None
        if row["payload"].get("by_user_id"):
            by = conn.execute("SELECT github_login, discord_user_id FROM users WHERE id = %s",
                              (row["payload"]["by_user_id"],)).fetchone()
        message = messages.dm(row["event"], {"id": row["request_id"], "title": row["title"], "scope": row["scope"]},
                              row["payload"], by, cfg.public_url, now)
        try:
            discord.send_dm(row["discord_user_id"], message)
        except DmBlocked:
            _finish(conn, row["id"], "skipped", "DMs fechadas (50007)")
            _warn_dm_blocked(conn, discord, cfg, row, now)
            return True
        except RateLimited as e:
            conn.execute("UPDATE notifications SET next_attempt_at = now() + %s WHERE id = %s",
                         (timedelta(seconds=e.retry_after), row["id"]))
            return True
        except Exception as e:  # DiscordError, rede ou Discord fora: tenta de novo mais tarde
            attempts = row["attempts"] + 1
            error = f"{type(e).__name__}: {e}"[:1000]
            if attempts >= MAX_ATTEMPTS:
                conn.execute("UPDATE notifications SET status = 'failed', attempts = %s, last_error = %s WHERE id = %s",
                             (attempts, error, row["id"]))
                log.warning("aviso %s desistido depois de %s tentativas: %s", row["id"], attempts, error)
            else:
                wait = timedelta(seconds=min(30 * 2 ** attempts, 3600))
                conn.execute("""UPDATE notifications SET attempts = %s, last_error = %s, next_attempt_at = now() + %s
                                WHERE id = %s""", (attempts, error, wait, row["id"]))
            return True
        _finish(conn, row["id"], "sent")
        log.info("DM %s (%s, requisição %s) enviada", row["id"], row["event"], row["request_id"])
        return True


QUEUE = """
    SELECT r.id, r.title, r.awaiting_dba_since, q.reminded_at
    FROM requests r
    JOIN LATERAL (SELECT max(id) AS id FROM migrations WHERE request_id = r.id) lm ON true
    LEFT JOIN dba_queue_reminders q ON q.request_id = r.id
    WHERE r.status = 'awaiting_dba' AND r.awaiting_dba_since IS NOT NULL
      AND check_batch_status(lm.id) = 'succeeded'
      AND NOT EXISTS (SELECT 1 FROM decisions d WHERE d.migration_id = lm.id AND d.origin = 'dba')
    ORDER BY r.awaiting_dba_since, r.id
"""


def stale_items(rows: list[dict], hours: BusinessHours, stale_hours: float, now: datetime) -> tuple[list[dict], bool]:
    """As requisições paradas há `stale_hours` úteis ou mais, e se alguma está devendo lembrete.

    Deve lembrete quem nunca foi lembrado desde que entrou na fila, ou foi há `stale_hours` úteis ou mais.
    """
    stale, due = [], False
    for r in rows:
        h = hours.between(r["awaiting_dba_since"], now)
        if h < stale_hours:
            continue
        stale.append({"id": r["id"], "title": r["title"], "hours": h})
        last = r["reminded_at"]
        if last is None or last < r["awaiting_dba_since"] or hours.between(last, now) >= stale_hours:
            due = True
    return stale, due


def remind(conn: Connection, discord: Discord, cfg: NotifierConfig, now: datetime | None = None) -> bool:
    """Lembra o @database no canal, só no horário útil. Devolve True se mandou."""
    now = now or datetime.now(timezone.utc)
    if not cfg.channel_id or not cfg.hours.is_open(now):
        return False
    with conn.transaction():
        if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtext('hub-dba-reminder')) AS ok").fetchone()["ok"]:
            return False
        items, due = stale_items(conn.execute(QUEUE).fetchall(), cfg.hours, cfg.stale_hours, now)
        if not due:
            return False
        try:
            discord.send(cfg.channel_id, messages.reminder(items, cfg.role_id, cfg.stale_hours, cfg.public_url, now))
        except (DiscordError, RateLimited, DmBlocked) as e:
            log.warning("lembrete da Fila do DBA falhou: %s", e)
            return False
        for i in items:
            conn.execute("""INSERT INTO dba_queue_reminders (request_id, reminded_at) VALUES (%s, %s)
                            ON CONFLICT (request_id) DO UPDATE SET reminded_at = EXCLUDED.reminded_at""", (i["id"], now))
    log.info("lembrete da Fila do DBA: %s requisições", len(items))
    return True
