"""Laço do hub-notifier: eventos → entregas (pelas regras de alerta), envio das entregas e os lembretes periódicos."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from psycopg import Connection
from psycopg.types.json import Jsonb

from ..alerts import catalog, engine
from ..alerts.render import MAX_LIST, absolute
from . import messages
from .business_hours import BusinessHours
from .discord_api import Discord, DiscordError, DmBlocked, RateLimited

log = logging.getLogger("hub.notifier")

MAX_ATTEMPTS = 8
DEFAULT_STALE_HOURS = 6
DM_BLOCKED_WARN_EVERY = timedelta(days=1)


@dataclass(frozen=True)
class NotifierConfig:
    bot_token: str
    channel_id: str           # canal do sistema: o aviso de DM fechada (e o canal adotado pelo lembrete semeado)
    role_id: str              # cargo adotado pelo lembrete semeado (uma vez)
    public_url: str
    hours: BusinessHours
    stale_hours: float        # HUB_DBA_STALE_BUSINESS_HOURS: só a adoção única (adopt_env); depois vale params.stale_hours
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


RULE_COLS = ("id, name, event, conditions, channel_id, role_ids, user_ids, mention_user_ids, dm_requester, dm_actor, "
             "template, params")


def adopt_env(conn: Connection, cfg: NotifierConfig) -> None:
    """Uma vez: o lembrete semeado herda o canal, o cargo e as horas úteis que vinham do .env
    (HUB_DISCORD_ALERT_CHANNEL_ID, HUB_DISCORD_DBA_ROLE_ID e HUB_DBA_STALE_BUSINESS_HOURS, esta só se for diferente
    do padrão 6), para quem já rodava não perder o lembrete. Depois disso, vale o que está na regra."""
    if not cfg.channel_id.isdigit():
        return
    adopted: dict = {"adopted_env": True}
    if cfg.stale_hours > 0 and cfg.stale_hours != DEFAULT_STALE_HOURS:
        adopted["stale_hours"] = cfg.stale_hours
    conn.execute(
        """UPDATE alert_rules SET channel_id = %s, role_ids = CASE WHEN %s <> '' THEN ARRAY[%s] ELSE role_ids END,
                                  dm_requester = false, params = params || %s
           WHERE seed_key = 'queue.dba_stale' AND channel_id IS NULL AND NOT params ? 'adopted_env'""",
        (cfg.channel_id, cfg.role_id if cfg.role_id.isdigit() else "", cfg.role_id, Jsonb(adopted)))


def _insert(conn: Connection, event: str, rule_id: int | None, alert_event_id: int | None, request_id: int | None,
            items: list[dict]) -> None:
    for d in items:
        conn.execute("""INSERT INTO notifications (event, request_id, recipient_user_id, rule_id, alert_event_id, kind,
                                                   channel_id, message)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                     (event, request_id, d["recipient_user_id"], rule_id, alert_event_id, d["kind"], d["channel_id"],
                      Jsonb(d["message"])))


def fan_out(conn: Connection, cfg: NotifierConfig) -> bool:
    """Processa o próximo evento: cruza com as regras ativas e grava as entregas. False se não há evento."""
    with conn.transaction():
        ev = conn.execute("""SELECT * FROM alert_events WHERE processed_at IS NULL ORDER BY id LIMIT 1
                             FOR UPDATE SKIP LOCKED""").fetchone()
        if ev is None:
            return False
        rules = conn.execute(f"SELECT {RULE_COLS} FROM alert_rules WHERE enabled AND event = %s ORDER BY id",
                             (ev["event"],)).fetchall()
        definition = catalog.BY_KEY.get(ev["event"])
        ctx = None
        if rules and definition:
            try:
                with conn.transaction():
                    ctx = catalog.context(conn, ev)
            except Exception:  # um evento que não dá para montar não pode travar os que vêm depois
                log.exception("evento %s (%s): erro ao montar o contexto, descartado", ev["id"], ev["event"])
        count = 0
        for rule in rules if ctx else []:
            try:
                with conn.transaction():  # savepoint: uma regra com template quebrado não derruba as outras
                    if not engine.matches(rule, ctx):
                        continue
                    out = engine.deliveries(conn, rule, definition, ctx, cfg.public_url, ev["created_at"])
                    _insert(conn, ev["event"], rule["id"], ev["id"], ctx.ids.get("request_id"), out)
                    count += len(out)
            except Exception:
                log.exception("evento %s (%s): a regra %s falhou e foi pulada", ev["id"], ev["event"], rule["id"])
        conn.execute("UPDATE alert_events SET processed_at = now() WHERE id = %s", (ev["id"],))
    if count:
        log.info("evento %s (%s): %s entregas", ev["id"], ev["event"], count)
    return True


PICK = """
    SELECT n.id, n.event, n.kind, n.channel_id, n.message, n.attempts, n.recipient_user_id, n.request_id,
           u.discord_user_id, u.discord_dm_blocked_warned_at, u.is_active
    FROM notifications n
    LEFT JOIN users u ON u.id = n.recipient_user_id
    WHERE n.status = 'pending' AND n.next_attempt_at <= now()
    ORDER BY n.next_attempt_at, n.id
    LIMIT 1
    FOR UPDATE OF n SKIP LOCKED
"""


def _finish(conn: Connection, nid: int, status: str, error: str | None = None) -> None:
    conn.execute("""UPDATE notifications SET status = %s, last_error = %s,
                    sent_at = CASE WHEN %s = 'sent' THEN now() END WHERE id = %s""", (status, error, status, nid))


def _warn_dm_blocked(conn: Connection, discord: Discord, cfg: NotifierConfig, row: dict, now: datetime) -> None:
    """Um aviso por dia no canal do sistema, sem o conteúdo da DM."""
    warned = row["discord_dm_blocked_warned_at"]
    if not cfg.channel_id or (warned is not None and now - warned < DM_BLOCKED_WARN_EVERY):
        return
    try:
        discord.send(cfg.channel_id, messages.dm_blocked(row["discord_user_id"], cfg.public_url))
    except Exception as e:  # o aviso é um favor: se falhar (limite, rede), a entrega já pulada não volta
        log.warning("aviso de DM fechada no canal falhou: %s", e)
        return
    conn.execute("UPDATE users SET discord_dm_blocked_warned_at = now() WHERE id = %s", (row["recipient_user_id"],))


def send_one(conn: Connection, discord: Discord, cfg: NotifierConfig, now: datetime | None = None) -> bool:
    """Manda a próxima entrega pendente (DM ou canal). Devolve False se não há nenhuma pronta. `conn` em autocommit."""
    now = now or datetime.now(timezone.utc)
    with conn.transaction():
        row = conn.execute(PICK).fetchone()
        if row is None:
            return False
        if row["message"] is None:
            _finish(conn, row["id"], "skipped", "sem mensagem montada")
            return True
        if row["kind"] == "dm" and (not row["is_active"] or not row["discord_user_id"]):
            _finish(conn, row["id"], "skipped", "sem Discord vinculado ou usuário inativo")
            return True
        try:
            if row["kind"] == "dm":
                discord.send_dm(row["discord_user_id"], row["message"])
            else:
                discord.send(row["channel_id"], row["message"])
        except DmBlocked:
            _finish(conn, row["id"], "skipped", "DMs fechadas (50007)")
            _warn_dm_blocked(conn, discord, cfg, row, now)
            return True
        except RateLimited as e:
            conn.execute("UPDATE notifications SET next_attempt_at = now() + %s WHERE id = %s",
                         (timedelta(seconds=e.retry_after), row["id"]))
            return True
        except DiscordError as e:
            if 400 <= e.status < 500:  # canal apagado, bot sem acesso, mensagem inválida: tentar de novo não resolve
                _finish(conn, row["id"], "failed", str(e)[:1000])
                log.warning("entrega %s recusada pelo Discord: %s", row["id"], e)
                return True
            _retry(conn, row, e)
            return True
        except Exception as e:  # rede ou Discord fora: tenta de novo mais tarde
            _retry(conn, row, e)
            return True
        _finish(conn, row["id"], "sent")
        log.info("entrega %s (%s, %s) enviada", row["id"], row["event"], row["kind"])
        return True


def _retry(conn: Connection, row: dict, e: Exception) -> None:
    attempts = row["attempts"] + 1
    error = f"{type(e).__name__}: {e}"[:1000]
    if attempts >= MAX_ATTEMPTS:
        conn.execute("UPDATE notifications SET status = 'failed', attempts = %s, last_error = %s WHERE id = %s",
                     (attempts, error, row["id"]))
        log.warning("entrega %s desistida depois de %s tentativas: %s", row["id"], attempts, error)
    else:
        wait = timedelta(seconds=min(30 * 2 ** attempts, 3600))
        conn.execute("""UPDATE notifications SET attempts = %s, last_error = %s, next_attempt_at = now() + %s
                        WHERE id = %s""", (attempts, error, wait, row["id"]))


# --- lembrete da Fila do DBA (regras do evento queue.dba_stale) ------------

QUEUE = """
    SELECT r.id, r.title, r.scope, r.awaiting_dba_since, q.reminded_at
    FROM requests r
    JOIN LATERAL (SELECT max(id) AS id FROM migrations WHERE request_id = r.id) lm ON true
    LEFT JOIN dba_queue_reminders q ON q.request_id = r.id AND q.rule_id = %s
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
        stale.append({"id": r["id"], "title": r["title"], "scope": r.get("scope"), "hours": h})
        last = r["reminded_at"]
        if last is None or last < r["awaiting_dba_since"] or hours.between(last, now) >= stale_hours:
            due = True
    return stale, due


def remind_rule(conn: Connection, cfg: NotifierConfig, rule: dict, now: datetime) -> bool:
    """O lembrete de uma regra: grava as entregas se alguma requisição está devendo. True se gravou."""
    stale_hours = float((rule["params"] or {}).get("stale_hours", DEFAULT_STALE_HOURS))
    with conn.transaction():
        if not conn.execute("SELECT pg_try_advisory_xact_lock(hashtext('hub-dba-reminder'), %s::int) AS ok",
                            (rule["id"],)).fetchone()["ok"]:
            return False
        rows = conn.execute(QUEUE, (rule["id"],)).fetchall()
        scopes = (rule["conditions"] or {}).get("scopes")
        if scopes:  # o filtro vale antes de decidir quem deve lembrete: uma parada de outro escopo não puxa o aviso
            rows = [r for r in rows if r["scope"] in scopes]
        items, due = stale_items(rows, cfg.hours, stale_hours, now)
        if not due:
            return False
        n = len(items)
        ctx = catalog.Context({"quantidade": str(n), "quantidade_texto": "1 requisição" if n == 1 else f"{n} requisições",
                               "horas": f"{stale_hours:g}"}, {})
        listed = [({"requisicao.id": str(i["id"]), "requisicao.titulo": i["title"][:90], "escopo": i["scope"] or "—",
                    "horas_parada": str(int(i["hours"]))}, absolute(cfg.public_url, f"/requests/{i['id']}"))
                  for i in items]
        out = engine.deliveries(conn, rule, catalog.BY_KEY["queue.dba_stale"], ctx, cfg.public_url, now,
                                items=listed, more=max(0, n - MAX_LIST))
        _insert(conn, "queue.dba_stale", rule["id"], None, None, out)
        for i in items:
            conn.execute("""INSERT INTO dba_queue_reminders (rule_id, request_id, reminded_at) VALUES (%s, %s, %s)
                            ON CONFLICT (rule_id, request_id) DO UPDATE SET reminded_at = EXCLUDED.reminded_at""",
                         (rule["id"], i["id"], now))
    log.info("lembrete da Fila do DBA (regra %s): %s requisições", rule["id"], len(items))
    return True


def remind(conn: Connection, cfg: NotifierConfig, now: datetime | None = None) -> bool:
    """Os lembretes de todas as regras ativas da Fila do DBA, só no horário útil. True se algum gravou entregas."""
    now = now or datetime.now(timezone.utc)
    if not cfg.hours.is_open(now):
        return False
    rules = conn.execute(f"SELECT {RULE_COLS} FROM alert_rules WHERE enabled AND event = 'queue.dba_stale' "
                         "ORDER BY id").fetchall()
    return any([remind_rule(conn, cfg, r, now) for r in rules])
