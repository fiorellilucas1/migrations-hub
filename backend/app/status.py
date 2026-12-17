"""A tela Status (`GET /status`, só gestor): o que cada processo está fazendo, a fila dele e como foram os últimos.

O sinal de vida vem de `hub.process_heartbeats` (ver app/heartbeat.py); o resto, das próprias filas: `check_runs` e
`releases` (runner), `requests` em `awaiting_publish` (worker), `deployments`, `drift_checks` e `drift_fixes`
(deployer) e `notifications` (notifier). Os títulos já saem prontos, como no `waiting` da home.
"""
from __future__ import annotations

from typing import Any

from psycopg import Connection

from .alerts.catalog import BY_KEY
from .generation import slugify

SERVICES = ("runner", "worker", "deployer", "notifier")
DOWN_AFTER_SECONDS = 30   # sem sinal há mais que isso: o processo caiu ou travou
QUEUE_LIMIT = 8
RECENT_LIMIT = 5
HISTORY_LIMIT = 30
CHECK_STEPS = ("preparar", "dry-run", "lint", "aplicar", "desfazer", "reaplicar")
RELEASE_STEPS = ("aplicar", "desfazer", "reaplicar")
PUBLISH_STEPS = (("arquivo", "arquivo"), ("git", "commit e push"), ("check", "check na fila"))


def _who(scope: str | None, login: str | None, *more: str | None) -> str:
    return " · ".join(x for x in (scope, login, *more) if x)


def _target(row: dict) -> str:
    return f"{row['client']} · {row['environment']}"


def _release_title(rel: dict) -> str:
    return f"Versão da {rel['jira_key']}" if rel.get("jira_key") else f"Versão de {rel['scope']}"


def _steps(names, done: dict[str, dict], current: str | None) -> list[dict[str, Any]]:
    """Os passos na ordem, com o estado de cada um: os que terminaram, o de agora e os que faltam."""
    out, reached = [], False
    for name, label in names:
        if name in done:
            out.append({"name": label, "status": done[name]["status"], "seconds": done[name].get("seconds")})
        elif not reached and (current is None or current == name):
            reached = True
            out.append({"name": label, "status": "running", "seconds": None})
        else:
            out.append({"name": label, "status": "todo", "seconds": None})
    return out


def _state(beat: dict | None) -> str:
    if beat is None:
        return "unknown"
    if beat["age"] > DOWN_AFTER_SECONDS:
        return "down"
    if beat["activity"] in ("idle", "disabled"):
        return beat["activity"]
    return "working"


def _base(service: str, beat: dict | None) -> dict[str, Any]:
    return {
        "service": service, "state": _state(beat),
        "instance": beat["instance"] if beat else None,
        "started_at": beat["started_at"] if beat else None,
        "seen_at": beat["seen_at"] if beat else None,
        "now": None, "queue_count": 0, "queue": [], "recent": [], "history": [],
        "avg_seconds": None, "last_24h": None, "last_hour": None, "attention": [], "last_release": None,
    }


def _history(rows: list[dict]) -> list[dict[str, Any]]:
    """Os últimos trabalhos, do mais antigo para o mais novo (a barra lê da esquerda para a direita)."""
    rows = sorted(rows, key=lambda r: r["at"], reverse=True)[:HISTORY_LIMIT]
    return [{"ok": r["ok"], "at": r["at"]} for r in reversed(rows)]


# --- runner ------------------------------------------------------------------

def _runner(conn: Connection, beat: dict | None) -> dict[str, Any]:
    out = _base("runner", beat)
    activity, ref = (beat["activity"], beat["ref"]) if beat else ("idle", {})
    testing_release = ref.get("release_id") if activity == "release" else None

    if activity == "check" and ref.get("check_run_id"):
        c = conn.execute(
            """SELECT cr.status, cr.progress, cr.result, cr.started_at, cr.scope, m.commit_sha,
                      r.id AS request_id, r.title, r.scope AS request_scope, u.github_login
               FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
               JOIN requests r ON r.id = m.request_id JOIN users u ON u.id = r.requester_id
               WHERE cr.id = %s""", (ref["check_run_id"],)).fetchone()
        if c:
            steps = c["progress"] if c["status"] == "running" else (c["result"] or {}).get("steps") or []
            done = {s["name"]: s for s in steps}
            out["now"] = {
                "kind": "check", "since": c["started_at"] or beat["activity_since"],
                "title": f"#{c['request_id']} {c['title']}",
                "detail": _who(c["scope"] or c["request_scope"], c["github_login"], f"commit {c['commit_sha'][:7]}"),
                "request_id": c["request_id"], "branch": None, "deploy": None,
                "steps": _steps([(n, n) for n in CHECK_STEPS], done,
                                None if c["status"] == "running" else "-"),
            }
    elif activity == "release" and testing_release:
        rel = conn.execute("""SELECT r.id, r.scope, r.jira_key,
                                     (SELECT count(*) FROM migrations m WHERE m.release_id = r.id) AS n
                              FROM releases r WHERE r.id = %s""", (testing_release,)).fetchone()
        if rel:
            step = ref.get("step")
            done = {n: {"status": "passed"} for n in RELEASE_STEPS[:RELEASE_STEPS.index(step)]} if step in RELEASE_STEPS else {}
            out["now"] = {
                "kind": "release", "since": beat["activity_since"], "title": _release_title(rel),
                "detail": f"{rel['n']} requisições · {rel['scope']} · aplica, desfaz e reaplica a versão inteira",
                "request_id": None, "branch": None, "deploy": None,
                "steps": _steps([(n, n) for n in RELEASE_STEPS], done, step if step in RELEASE_STEPS else "-"),
            }
    elif activity == "schema" and ref.get("scope"):
        out["now"] = {"kind": "schema", "since": beat["activity_since"],
                      "title": f"Estado do schema de {ref['scope']}",
                      "detail": "a fila de checks está vazia: monta o modelo do escopo e lê o schema",
                      "request_id": None, "branch": None, "deploy": None, "steps": []}

    releases = conn.execute(
        """SELECT r.id, r.scope, r.jira_key, (SELECT count(*) FROM migrations m WHERE m.release_id = r.id) AS n
           FROM releases r WHERE r.status = 'closing' AND r.checked_main IS NULL ORDER BY r.id""").fetchall()
    releases = [r for r in releases if r["id"] != testing_release]
    checks = conn.execute(
        """SELECT cr.created_at, cr.scope, r.id AS request_id, r.title, r.scope AS request_scope, r.status,
                  u.github_login, count(*) OVER () AS total
           FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
           JOIN requests r ON r.id = m.request_id JOIN users u ON u.id = r.requester_id
           WHERE cr.status = 'queued' ORDER BY cr.created_at, cr.id LIMIT %s""", (QUEUE_LIMIT,)).fetchall()
    out["queue_count"] = len(releases) + (checks[0]["total"] if checks else 0)
    out["queue"] = [{"kind": "release", "title": f"Fechar a {_release_title(r).lower()}",
                     "detail": f"{r['n']} requisições · passa na frente dos checks", "since": None,
                     "request_id": None, "error": None} for r in releases]
    out["queue"] += [{"kind": "check", "title": f"#{c['request_id']} {c['title']}",
                      "detail": _who(c["scope"] or c["request_scope"], c["github_login"],
                                     "de novo: a main mudou" if c["status"] == "awaiting_dba" else None),
                      "since": c["created_at"], "request_id": c["request_id"], "error": None} for c in checks]
    out["queue"] = out["queue"][:QUEUE_LIMIT]

    last = conn.execute(
        """SELECT cr.status, cr.started_at, cr.finished_at AS at, r.id AS request_id, r.title
           FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id JOIN requests r ON r.id = m.request_id
           WHERE cr.status IN ('succeeded', 'failed', 'error') AND cr.finished_at IS NOT NULL
           ORDER BY cr.finished_at DESC LIMIT %s""", (HISTORY_LIMIT,)).fetchall()
    words = {"succeeded": ("passou", "ok"), "failed": ("reprovou", "rejected"), "error": ("deu erro do hub", "error")}
    out["recent"] = [{"kind": "check", "text": f"#{c['request_id']} {words[c['status']][0]}", "at": c["at"],
                      "outcome": words[c["status"]][1], "request_id": c["request_id"]} for c in last[:RECENT_LIMIT]]
    out["history"] = _history([{"ok": c["status"] != "error", "at": c["at"]} for c in last])
    secs = [(c["at"] - c["started_at"]).total_seconds() for c in last if c["started_at"]]
    out["avg_seconds"] = round(sum(secs) / len(secs), 1) if secs else None
    return out


# --- worker ------------------------------------------------------------------

def _worker(conn: Connection, beat: dict | None) -> dict[str, Any]:
    out = _base("worker", beat)
    activity, ref = (beat["activity"], beat["ref"]) if beat else ("idle", {})
    publishing = ref.get("request_id") if activity == "publish" else None

    if publishing:
        r = conn.execute("""SELECT r.id, r.title, r.scope, r.branch, u.github_login FROM requests r
                            JOIN users u ON u.id = r.requester_id WHERE r.id = %s""", (publishing,)).fetchone()
        if r:
            step = ref.get("step")
            keys = [k for k, _ in PUBLISH_STEPS]
            done = {k: {"status": "passed"} for k in keys[:keys.index(step)]} if step in keys else {}
            out["now"] = {
                "kind": "publish", "since": beat["activity_since"], "title": f"#{r['id']} {r['title']}",
                "detail": _who(r["scope"], f"commit no nome de {r['github_login']}"),
                "request_id": r["id"], "deploy": None,
                "branch": r["branch"] or f"migration/{r['id']}-{slugify(r['title'])}",
                "steps": _steps(PUBLISH_STEPS, done, step if step in keys else "-"),
            }
    elif activity == "finish_release" and ref.get("release_id"):
        rel = conn.execute("SELECT id, scope, jira_key FROM releases WHERE id = %s", (ref["release_id"],)).fetchone()
        if rel:
            out["now"] = {"kind": "finish_release", "since": beat["activity_since"],
                          "title": f"Gravando a {_release_title(rel).lower()} na main",
                          "detail": "numera a versão e as requisições dela e faz o commit do changelog.yaml",
                          "request_id": None, "branch": None, "deploy": None, "steps": []}

    rows = conn.execute(
        """SELECT r.id, r.title, r.scope, r.updated_at, r.publish_error, u.github_login, count(*) OVER () AS total
           FROM requests r JOIN users u ON u.id = r.requester_id
           WHERE r.status = 'awaiting_publish' AND r.id IS DISTINCT FROM %s
           ORDER BY r.updated_at, r.id LIMIT %s""", (publishing, QUEUE_LIMIT)).fetchall()
    finishing = conn.execute(
        """SELECT id, scope, jira_key FROM releases WHERE status = 'closing' AND checked_main IS NOT NULL
           AND id IS DISTINCT FROM %s ORDER BY id""",
        (ref.get("release_id") if activity == "finish_release" else None,)).fetchall()
    out["queue_count"] = len(finishing) + (rows[0]["total"] if rows else 0)
    out["queue"] = ([{"kind": "finish_release", "title": f"Gravar a {_release_title(f).lower()} na main",
                      "detail": "o runner já testou a versão inteira", "since": None, "request_id": None,
                      "error": None} for f in finishing]
                    + [{"kind": "publish", "title": f"#{r['id']} {r['title']}",
                        "detail": _who(r["scope"], r["github_login"],
                                       "de novo, depois do erro de Git" if r["publish_error"] else None),
                        "since": r["updated_at"], "request_id": r["id"], "error": r["publish_error"]} for r in rows]
                    )[:QUEUE_LIMIT]
    out["attention"] = [{"request_id": r["id"], "title": f"#{r['id']} {r['title']}", "error": r["publish_error"],
                         "since": r["updated_at"]}
                        for r in conn.execute(
                            """SELECT id, title, updated_at, publish_error FROM requests
                               WHERE status = 'awaiting_publish' AND publish_error IS NOT NULL
                               ORDER BY updated_at LIMIT 3""").fetchall()]

    published = conn.execute(
        """SELECT m.created_at AS at, m.request_id, m.commit_sha FROM migrations m
           ORDER BY m.created_at DESC LIMIT %s""", (HISTORY_LIMIT,)).fetchall()
    out["recent"] = [{"kind": "publish", "text": f"#{p['request_id']} publicada (commit {p['commit_sha'][:7]})",
                      "at": p["at"], "outcome": "ok", "request_id": p["request_id"]} for p in published[:RECENT_LIMIT]]
    failing = conn.execute("""SELECT updated_at AS at FROM requests
                              WHERE status = 'awaiting_publish' AND publish_error IS NOT NULL""").fetchall()
    out["history"] = _history([{"ok": True, "at": p["at"]} for p in published]
                              + [{"ok": False, "at": f["at"]} for f in failing])
    out["last_24h"] = conn.execute(
        "SELECT count(*) AS n FROM migrations WHERE created_at > now() - interval '24 hours'").fetchone()["n"]
    out["last_release"] = conn.execute(
        """SELECT release_label(id) AS label FROM releases WHERE status = 'closed'
           ORDER BY closed_at DESC NULLS LAST, id DESC LIMIT 1""").fetchone() or {"label": None}
    out["last_release"] = out["last_release"]["label"]
    return out


# --- deployer ----------------------------------------------------------------

BATCH = "d.target_database_id, d.created_at, d.executed_by, d.kind"


def _deploy_now(conn: Connection, beat: dict, deployment_id: int) -> dict[str, Any] | None:
    d = conn.execute(
        f"""SELECT d.id, {BATCH}, d.status, t.client, t.environment, u.github_login,
                   r.id AS request_id, r.title, coalesce(release_label(m.release_id), '#' || m.request_id) AS label
            FROM deployments d JOIN target_databases t ON t.id = d.target_database_id
            JOIN users u ON u.id = d.executed_by JOIN migrations m ON m.id = d.migration_id
            JOIN requests r ON r.id = m.request_id WHERE d.id = %s""", (deployment_id,)).fetchone()
    if d is None:
        return None
    batch = conn.execute(
        """SELECT d.status, coalesce(release_label(m.release_id), '#' || m.request_id) AS label
           FROM deployments d JOIN migrations m ON m.id = d.migration_id
           WHERE d.target_database_id = %s AND d.created_at = %s AND d.executed_by = %s AND d.kind = %s
           ORDER BY d.id""", (d["target_database_id"], d["created_at"], d["executed_by"], d["kind"])).fetchall()
    segments: list[dict[str, Any]] = []
    for b in batch:
        if not segments or segments[-1]["label"] != b["label"]:
            segments.append({"label": b["label"], "total": 0, "done": 0})
        segments[-1]["total"] += 1
        segments[-1]["done"] += b["status"] == "succeeded"
    return {
        "kind": "deploy", "since": beat["activity_since"], "title": _target(d),
        "detail": f"pedido por {d['github_login']}", "request_id": d["request_id"], "branch": None, "steps": [],
        "deploy": {"kind": d["kind"], "version": d["label"], "done": sum(s["done"] for s in segments),
                   "total": len(batch), "current": f"#{d['request_id']} {d['title']}", "segments": segments},
    }


def _deployer(conn: Connection, beat: dict | None) -> dict[str, Any]:
    out = _base("deployer", beat)
    activity, ref = (beat["activity"], beat["ref"]) if beat else ("idle", {})
    current_batch = None
    if activity == "deploy" and ref.get("deployment_id"):
        out["now"] = _deploy_now(conn, beat, ref["deployment_id"])
        current_batch = conn.execute(f"SELECT {BATCH} FROM deployments d WHERE d.id = %s",
                                     (ref["deployment_id"],)).fetchone()
    elif activity in ("drift_check", "drift_fix") and ref.get("target_database_id"):
        t = conn.execute("SELECT client, environment FROM target_databases WHERE id = %s",
                         (ref["target_database_id"],)).fetchone()
        if t:
            fixing = activity == "drift_fix"
            out["now"] = {"kind": activity, "since": beat["activity_since"],
                          "title": f"{'Corrigindo' if fixing else 'Comparando'} o drift de {_target(t)}",
                          "detail": ("a correção aprovada pelo DBA, testada na cópia antes" if fixing
                                     else "o schema do banco contra o esperado (a v0 e as versões aplicadas)"),
                          "request_id": None, "branch": None, "deploy": None, "steps": []}

    batches = conn.execute(
        f"""SELECT {BATCH}, t.client, t.environment, u.github_login, count(*) AS n,
                   (SELECT coalesce(release_label(m.release_id), '#' || m.request_id) FROM deployments x
                    JOIN migrations m ON m.id = x.migration_id WHERE x.id = max(d.id)) AS label
            FROM deployments d JOIN target_databases t ON t.id = d.target_database_id
            JOIN users u ON u.id = d.executed_by
            WHERE d.status = 'queued'
            GROUP BY {BATCH}, t.client, t.environment, u.github_login ORDER BY min(d.id)""").fetchall()
    key = (lambda b: (b["target_database_id"], b["created_at"], b["executed_by"], b["kind"]))
    batches = [b for b in batches if current_batch is None or key(b) != key(current_batch)]
    drift = conn.execute(
        """SELECT 'drift_check' AS kind, c.created_at, t.client, t.environment FROM drift_checks c
           JOIN target_databases t ON t.id = c.target_database_id WHERE c.status = 'queued'
           UNION ALL
           SELECT 'drift_fix', f.decided_at, t.client, t.environment FROM drift_fixes f
           JOIN target_databases t ON t.id = f.target_database_id WHERE f.status = 'approved'
           ORDER BY 2""").fetchall()
    out["queue_count"] = len(batches) + len(drift)
    out["queue"] = ([{"kind": b["kind"],
                      "title": (f"Até a {b['label']} em {_target(b)}" if b["kind"] == "apply"
                                else f"Desfazer até antes da {b['label']} em {_target(b)}"),
                      "detail": f"{b['n']} requisiç{'ão' if b['n'] == 1 else 'ões'} · {b['github_login']}",
                      "since": b["created_at"], "request_id": None, "error": None} for b in batches]
                    + [{"kind": x["kind"],
                        "title": f"{'Corrigir o drift' if x['kind'] == 'drift_fix' else 'Drift'} de {_target(x)}",
                        "detail": "aprovada pelo DBA" if x["kind"] == "drift_fix" else "comparação na fila",
                        "since": x["created_at"], "request_id": None, "error": None} for x in drift])[:QUEUE_LIMIT]

    finished = conn.execute(
        f"""SELECT {BATCH}, t.client, t.environment, max(d.finished_at) AS at, bool_or(d.status = 'failed') AS failed,
                   (SELECT m.request_id FROM deployments x JOIN migrations m ON m.id = x.migration_id
                    WHERE x.id = min(d.id) FILTER (WHERE d.status = 'failed')) AS failed_request,
                   (SELECT coalesce(release_label(m.release_id), '#' || m.request_id) FROM deployments x
                    JOIN migrations m ON m.id = x.migration_id WHERE x.id = max(d.id)) AS label
            FROM deployments d JOIN target_databases t ON t.id = d.target_database_id
            GROUP BY {BATCH}, t.client, t.environment
            HAVING bool_and(d.status IN ('succeeded', 'failed', 'canceled'))
            ORDER BY max(d.finished_at) DESC NULLS LAST LIMIT %s""", (RECENT_LIMIT,)).fetchall()
    checks = conn.execute(
        """SELECT c.status, c.color, c.finished_at AS at, t.client, t.environment FROM drift_checks c
           JOIN target_databases t ON t.id = c.target_database_id
           WHERE c.status IN ('done', 'error') AND c.finished_at IS NOT NULL
           ORDER BY c.finished_at DESC LIMIT %s""", (RECENT_LIMIT,)).fetchall()
    verb = {"apply": "", "rollback": "desfeita "}
    recent = [{"kind": b["kind"], "at": b["at"], "request_id": b["failed_request"],
               "outcome": "error" if b["failed"] else "ok",
               "text": (f"{b['label']} {verb[b['kind']]}em {_target(b)} falhou no #{b['failed_request']}" if b["failed"]
                        else f"{b['label']} {verb[b['kind']]}em {_target(b)} concluída")} for b in finished if b["at"]]
    colors = {"ok": "sem diferença", "yellow": "com diferença que volta", "red": "com diferença para o DBA"}
    recent += [{"kind": "drift_check", "at": c["at"], "request_id": None,
                "outcome": "error" if c["status"] == "error" else "ok",
                "text": f"Drift de {_target(c)}: " + ("erro na comparação" if c["status"] == "error"
                                                      else colors.get(c["color"], c["color"]))} for c in checks]
    out["recent"] = sorted(recent, key=lambda r: r["at"], reverse=True)[:RECENT_LIMIT]

    jobs = conn.execute(
        """SELECT status, started_at, finished_at AS at FROM deployments
           WHERE status IN ('succeeded', 'failed') AND finished_at IS NOT NULL
           ORDER BY finished_at DESC LIMIT %s""", (HISTORY_LIMIT,)).fetchall()
    drift_jobs = conn.execute(
        """SELECT status, finished_at AS at FROM drift_checks WHERE status IN ('done', 'error')
           AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT %s""", (HISTORY_LIMIT,)).fetchall()
    out["history"] = _history([{"ok": j["status"] == "succeeded", "at": j["at"]} for j in jobs]
                              + [{"ok": j["status"] == "done", "at": j["at"]} for j in drift_jobs])
    secs = [(j["at"] - j["started_at"]).total_seconds() for j in jobs if j["started_at"]]
    out["avg_seconds"] = round(sum(secs) / len(secs), 1) if secs else None
    return out


# --- notifier ----------------------------------------------------------------

def _event(key: str) -> str:
    ev = BY_KEY.get(key)
    return ev.label if ev else key


def _notifier(conn: Connection, beat: dict | None) -> dict[str, Any]:
    out = _base("notifier", beat)
    if beat and beat["activity"] == "notify":
        out["now"] = {"kind": "notify", "since": beat["activity_since"], "title": "Mandando alertas no Discord",
                      "detail": None, "request_id": None, "branch": None, "deploy": None, "steps": []}
    where = {"dm": "DM", "channel": "canal"}
    pending = conn.execute(
        """SELECT n.event, n.kind, n.created_at, n.request_id, n.attempts, n.last_error, u.github_login,
                  count(*) OVER () AS total
           FROM notifications n LEFT JOIN users u ON u.id = n.recipient_user_id
           WHERE n.status = 'pending' ORDER BY n.next_attempt_at, n.id LIMIT %s""", (QUEUE_LIMIT,)).fetchall()
    out["queue_count"] = pending[0]["total"] if pending else 0
    out["queue"] = [{"kind": "notify", "title": _event(p["event"]),
                     "detail": _who(where.get(p["kind"], p["kind"]), p["github_login"],
                                    f"{p['attempts']} tentativas" if p["attempts"] else None),
                     "since": p["created_at"], "request_id": p["request_id"], "error": p["last_error"]}
                    for p in pending]
    done = conn.execute(
        """SELECT n.event, n.kind, n.status, coalesce(n.sent_at, n.next_attempt_at) AS at, n.request_id,
                  u.github_login
           FROM notifications n LEFT JOIN users u ON u.id = n.recipient_user_id
           WHERE n.status IN ('sent', 'failed') ORDER BY coalesce(n.sent_at, n.next_attempt_at) DESC LIMIT %s""",
        (HISTORY_LIMIT,)).fetchall()
    out["recent"] = [{"kind": "notify", "at": n["at"], "request_id": n["request_id"],
                      "outcome": "ok" if n["status"] == "sent" else "error",
                      "text": f"{_event(n['event'])} · " + (
                          f"DM para {n['github_login']}" if n["kind"] == "dm" and n["github_login"] else
                          where.get(n["kind"], n["kind"]))
                      + ("" if n["status"] == "sent" else " (falhou)")} for n in done[:RECENT_LIMIT]]
    out["history"] = _history([{"ok": n["status"] == "sent", "at": n["at"]} for n in done])
    out["last_hour"] = conn.execute(
        "SELECT count(*) AS n FROM notifications WHERE status = 'sent' AND sent_at > now() - interval '1 hour'"
    ).fetchone()["n"]
    return out


def build(conn: Connection) -> dict[str, Any]:
    beats = {b["service"]: b for b in conn.execute(
        """SELECT DISTINCT ON (service) service, instance, started_at, seen_at, activity, activity_since, ref,
                  extract(epoch FROM now() - seen_at)::float AS age
           FROM process_heartbeats ORDER BY service, seen_at DESC""").fetchall()}
    build_one = {"runner": _runner, "worker": _worker, "deployer": _deployer, "notifier": _notifier}
    return {"generated_at": conn.execute("SELECT now() AS n").fetchone()["n"],
            "processes": [build_one[s](conn, beats.get(s)) for s in SERVICES]}
