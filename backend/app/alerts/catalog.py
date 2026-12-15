"""O catálogo de eventos que uma regra de alerta pode escutar: o que cada um oferece para a mensagem.

Cada evento declara as variáveis (`{{chave}}`) com um valor de exemplo (a prévia da tela e o "Enviar teste" usam),
os links que viram botões, os filtros que aceita e se tem "quem pediu" e "quem fez". `context` monta os valores de
verdade a partir de uma linha de `hub.alert_events`.

Alerta novo no futuro: uma entrada em EVENTS (e um loader, se for de um grupo novo) e uma chamada de
`app.alerts.emit` onde a coisa acontece.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from psycopg import Connection

# Menções de exemplo da prévia: o front mostra estes IDs com os nomes de SAMPLE_NAMES.
SAMPLE_REQUESTER, SAMPLE_ACTOR = "100000000000000001", "100000000000000002"
SAMPLE_NAMES = {SAMPLE_REQUESTER: "Ana Souza", SAMPLE_ACTOR: "Bruno Costa"}


@dataclass(frozen=True)
class Var:
    key: str
    label: str
    sample: str


@dataclass(frozen=True)
class EventDef:
    key: str
    group: str
    label: str
    vars: tuple[Var, ...]
    links: tuple[str, ...]
    filters: tuple[str, ...] = ()
    has_requester: bool = False
    has_actor: bool = False
    periodic: bool = False          # disparado pelo relógio (lembrete), não por uma mudança
    item_vars: tuple[Var, ...] = ()  # eventos em lista: as variáveis de cada item


LINKS: dict[str, tuple[str, str]] = {
    "requisicao": ("Requisição", "/requests/{request_id}"),
    "corrigir": ("Corrigir requisição", "/requests/{request_id}/edit"),
    "fila": ("Fila do DBA", "/review"),
    "banco": ("Banco", "/databases/{target_database_id}"),
    "versoes": ("Versões", "/versions"),
    "matriz": ("Matriz", "/matrix"),
    "gestao": ("Gestão", "/gestao"),
}

# Toda regra tem as menções que ela mesma configura.
MENTION_VARS = (Var("cargos", "Cargos marcados", "<@&100000000000000009>"),
                Var("pessoas", "Pessoas marcadas", f"<@{SAMPLE_ACTOR}>"))

_REQ = (Var("requisicao.id", "Nº da requisição", "482"),
        Var("requisicao.titulo", "Título da requisição", "Índice em pedidos.cliente_id"),
        Var("escopo", "Escopo", "vendas"),
        Var("quem_pediu", "Quem pediu", f"<@{SAMPLE_REQUESTER}>"),
        Var("demanda", "Demanda do Jira", "DB-312"))
_ACTOR = Var("quem_fez", "Quem fez", f"<@{SAMPLE_ACTOR}>")
_REQ_LINKS = ("requisicao", "corrigir", "fila", "versoes")
_REQ_FILTERS = ("scopes", "skip_self", "requester_without_merge")

_DEPLOY = (*_REQ, Var("quem_fez", "Quem rodou", f"<@{SAMPLE_ACTOR}>"),
           Var("versao", "Versão", "1.2"), Var("ambiente", "Ambiente", "prod"),
           Var("banco", "Banco", "vendas · prod"), Var("tipo", "Tipo (deploy ou rollback)", "deploy"))
_DEPLOY_LINKS = ("banco", "requisicao", "matriz", "versoes")
_DEPLOY_FILTERS = ("scopes", "environments", "kinds", "skip_self")

_DRIFT = (Var("banco", "Banco", "vendas · prod"), Var("ambiente", "Ambiente", "prod"), Var("escopo", "Escopo", "vendas"))
_DRIFT_LINKS = ("banco", "matriz")
_DRIFT_FILTERS = ("scopes", "environments")

EVENTS: tuple[EventDef, ...] = (
    EventDef("request.created", "Requisição", "Requisição criada",
             (*_REQ, Var("reversao", "É reversão (sim ou não)", "não")), _REQ_LINKS, _REQ_FILTERS, has_requester=True),
    EventDef("request.edited", "Requisição", "Requisição corrigida", _REQ, _REQ_LINKS, _REQ_FILTERS, has_requester=True),
    EventDef("request.generation_failed", "Requisição", "Falha na geração",
             (*_REQ, Var("erro", "Erro", "A coluna status já existe em pedidos.")), _REQ_LINKS, _REQ_FILTERS,
             has_requester=True),
    EventDef("request.publish_failed", "Requisição", "Falha ao publicar",
             (*_REQ, Var("erro", "Erro", "GitError: o repositório recusou o push.")), _REQ_LINKS, _REQ_FILTERS,
             has_requester=True),
    EventDef("request.rejected_auto", "Requisição", "Reprovada nos checks",
             (*_REQ, Var("motivo", "Motivo", "vendas/dev: ERROR: column \"status\" already exists")), _REQ_LINKS,
             _REQ_FILTERS, has_requester=True),
    EventDef("request.awaiting_dba", "Requisição", "Entrou na Fila do DBA", _REQ, _REQ_LINKS, _REQ_FILTERS,
             has_requester=True),
    EventDef("request.approved", "Requisição", "Aprovada",
             (*_REQ, _ACTOR, Var("versao", "Versão em que entrou", "1.2")), _REQ_LINKS, _REQ_FILTERS,
             has_requester=True, has_actor=True),
    EventDef("request.rejected_dba", "Requisição", "Reprovada pelo DBA",
             (*_REQ, _ACTOR, Var("motivo", "Motivo", "Use NOT VALID na constraint.")), _REQ_LINKS, _REQ_FILTERS,
             has_requester=True, has_actor=True),
    EventDef("request.merged", "Requisição", "Entrou na versão", (*_REQ, _ACTOR, Var("versao", "Versão", "1.2")),
             _REQ_LINKS, _REQ_FILTERS, has_requester=True, has_actor=True),
    EventDef("queue.dba_stale", "Fila do DBA", "Parada na Fila do DBA há N horas úteis",
             (Var("quantidade", "Quantidade", "3"), Var("quantidade_texto", "Quantidade por extenso", "3 requisições"),
              Var("horas", "Horas úteis da regra", "6")),
             ("fila",), periodic=True,
             item_vars=(Var("requisicao.id", "Nº da requisição", "482"),
                        Var("requisicao.titulo", "Título da requisição", "Índice em pedidos.cliente_id"),
                        Var("escopo", "Escopo", "vendas"), Var("horas_parada", "Horas úteis parada", "14"))),
    EventDef("deploy.queued", "Deploy", "Deploy pedido",
             (*_DEPLOY, Var("quantidade", "Quantidade de versões", "2"), Var("versoes", "Versões", "1.1, 1.2"),
              Var("motivo", "Motivo de furar a ordem", "")),
             _DEPLOY_LINKS, _DEPLOY_FILTERS, has_requester=True, has_actor=True),
    EventDef("deploy.succeeded", "Deploy", "Deploy concluído", (*_DEPLOY, Var("duracao", "Duração", "2 min 14 s")),
             _DEPLOY_LINKS, _DEPLOY_FILTERS, has_requester=True, has_actor=True),
    EventDef("deploy.failed", "Deploy", "Deploy falhou",
             (*_DEPLOY, Var("duracao", "Duração", "2 min 14 s"),
              Var("erro", "Erro (fim do log)", "ERROR: relation \"pedidos\" does not exist (SQLSTATE 42P01)")),
             _DEPLOY_LINKS, _DEPLOY_FILTERS, has_requester=True, has_actor=True),
    EventDef("deploy.canceled", "Deploy", "Deploy cancelado",
             (*_DEPLOY, Var("quantidade", "Quantidade cancelada", "2"),
              Var("motivo", "Motivo", "Não rodou: a versão 36 falhou antes (deploy #91).")),
             _DEPLOY_LINKS, _DEPLOY_FILTERS, has_requester=True, has_actor=True),
    EventDef("drift.detected", "Drift", "Drift detectado",
             (*_DRIFT, Var("cor", "Cor (amarelo ou vermelho)", "amarelo"),
              Var("diferencas", "Diferenças", "3 diferenças"), _ACTOR),
             _DRIFT_LINKS, (*_DRIFT_FILTERS, "colors"), has_actor=True),
    EventDef("drift.error", "Drift", "Comparação de drift com erro",
             (*_DRIFT, Var("erro", "Erro (fim do log)", "Erro do hub: OperationalError: connection refused")),
             _DRIFT_LINKS, _DRIFT_FILTERS),
    EventDef("drift.fix_proposed", "Drift", "Correção de drift proposta",
             (*_DRIFT, Var("diferencas", "Diferenças", "3 diferenças")), (*_DRIFT_LINKS, "fila"), _DRIFT_FILTERS),
    EventDef("drift.fix_approved", "Drift", "Correção de drift aprovada", (*_DRIFT, _ACTOR), _DRIFT_LINKS,
             _DRIFT_FILTERS, has_actor=True),
    EventDef("drift.fix_rejected", "Drift", "Correção de drift recusada",
             (*_DRIFT, _ACTOR, Var("motivo", "Motivo", "A coluna foi criada de propósito.")), _DRIFT_LINKS,
             _DRIFT_FILTERS, has_actor=True),
    EventDef("drift.fix_applied", "Drift", "Correção de drift aplicada", (*_DRIFT, _ACTOR), _DRIFT_LINKS,
             _DRIFT_FILTERS, has_actor=True),
    EventDef("drift.fix_failed", "Drift", "Correção de drift falhou",
             (*_DRIFT, _ACTOR, Var("motivo", "Motivo", "depois da correção o banco não ficou no esperado")),
             _DRIFT_LINKS, _DRIFT_FILTERS, has_actor=True),
    EventDef("users.permissions_changed", "Gestão", "Permissões alteradas",
             (Var("usuario", "Usuário alterado", f"<@{SAMPLE_REQUESTER}>"), _ACTOR,
              Var("mudancas", "Mudanças", "can_create: false → true")), ("gestao",), has_actor=True),
)
BY_KEY = {e.key: e for e in EVENTS}
FILTERS = ("scopes", "environments", "kinds", "colors", "skip_self", "requester_without_merge")


def var_keys(ev: EventDef) -> set[str]:
    return {v.key for v in ev.vars} | {v.key for v in MENTION_VARS}


def samples(ev: EventDef) -> dict[str, str]:
    return {v.key: v.sample for v in (*ev.vars, *MENTION_VARS)}


def as_json() -> dict[str, Any]:
    """O catálogo para a tela (GET /alerts/catalog)."""
    def var(v: Var) -> dict[str, str]:
        return {"key": v.key, "label": v.label, "sample": v.sample}
    return {
        "events": [{"key": e.key, "group": e.group, "label": e.label, "vars": [var(v) for v in (*e.vars, *MENTION_VARS)],
                    "item_vars": [var(v) for v in e.item_vars], "links": list(e.links), "filters": list(e.filters),
                    "has_requester": e.has_requester, "has_actor": e.has_actor, "periodic": e.periodic}
                   for e in EVENTS],
        "links": [{"key": k, "label": label} for k, (label, _) in LINKS.items()],
        "sample_names": SAMPLE_NAMES,
    }


# --- valores de verdade ----------------------------------------------------

USER_COLS = "id, github_login, name, discord_user_id, is_active, can_merge"


def mention(user: dict | None) -> str:
    """Menção no Discord se a pessoa vinculou a conta; senão o login do GitHub em negrito."""
    if not user:
        return "o hub"
    return f"<@{user['discord_user_id']}>" if user.get("discord_user_id") else f"**{user['github_login']}**"


@dataclass
class Context:
    """O que uma regra precisa para decidir e montar a mensagem de um evento."""
    vars: dict[str, str]
    ids: dict[str, Any]                       # request_id, target_database_id... (para os links)
    requester: dict | None = None
    actor: dict | None = None
    facts: dict[str, Any] = field(default_factory=dict)  # scope, environment, kind, color (para os filtros)


def _user(conn: Connection, user_id: int | None) -> dict | None:
    if user_id is None:
        return None
    return conn.execute(f"SELECT {USER_COLS} FROM users WHERE id = %s", (user_id,)).fetchone()


def _duration(start, end) -> str:
    if not (start and end):
        return ""
    s = int((end - start).total_seconds())
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


def _tail(text: str | None, n: int = 900) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else "…" + text[-(n - 1):]


def _request_vars(r: dict, requester: dict | None) -> dict[str, str]:
    return {"requisicao.id": str(r["id"]), "requisicao.titulo": r["title"], "escopo": r["scope"] or "—",
            "quem_pediu": mention(requester), "demanda": r.get("jira_issue_key") or "—"}


def context(conn: Connection, ev: dict) -> Context | None:
    """Os valores de um evento gravado em hub.alert_events. None: o que ele cita não existe mais."""
    group = ev["event"].split(".")[0]
    payload = ev["payload"] or {}
    actor = _user(conn, ev["actor_user_id"])
    if group == "request":
        r = conn.execute("""SELECT r.id, r.title, r.scope, r.requester_id, r.reverts_version, r.reverts_release_id, r.jira_issue_key,
                                   (SELECT release_label(m.release_id) FROM migrations m WHERE m.request_id = r.id
                                    AND m.merged_at IS NOT NULL ORDER BY m.id DESC LIMIT 1) AS version
                            FROM requests r WHERE r.id = %s""", (ev["request_id"],)).fetchone()
        if r is None:
            return None
        requester = _user(conn, r["requester_id"])
        v = _request_vars(r, requester) | {
            "quem_fez": mention(actor),
            "reversao": "sim" if r["reverts_version"] or r["reverts_release_id"] else "não",
            # Numa versão aberta: ainda sem número, vai a demanda.
            "versao": payload.get("release") or r["version"] or (f"aberta {r['jira_issue_key']}" if r["jira_issue_key"] else ""),
            "erro": payload.get("error") or "Erro desconhecido.",
            "motivo": payload.get("reason") or ("Checks reprovaram." if ev["event"] == "request.rejected_auto"
                                                else "Sem motivo informado."),
        }
        return Context(v, {"request_id": r["id"]}, requester, actor, {"scope": r["scope"]})
    if group == "deploy":
        d = conn.execute("""SELECT d.id, d.kind, d.executed_by, d.started_at, d.finished_at, d.log, d.override_reason,
                                   coalesce(release_label(m.release_id), '#' || m.request_id) AS release_label,
                                   r.id AS request_id, r.title, r.scope, r.requester_id,
                                   r.jira_issue_key,
                                   t.id AS target_database_id, t.client, t.environment
                            FROM deployments d JOIN migrations m ON m.id = d.migration_id
                            JOIN requests r ON r.id = m.request_id
                            JOIN target_databases t ON t.id = d.target_database_id
                            WHERE d.id = %s""", (ev["deployment_id"],)).fetchone()
        if d is None:
            return None
        requester = _user(conn, d["requester_id"])
        actor = actor or _user(conn, d["executed_by"])
        v = _request_vars({"id": d["request_id"], "title": d["title"], "scope": d["scope"],
                           "jira_issue_key": d["jira_issue_key"]}, requester) | {
            "quem_fez": mention(actor), "versao": d["release_label"], "ambiente": d["environment"],
            "banco": f"{d['client']} · {d['environment']}", "tipo": "rollback" if d["kind"] == "rollback" else "deploy",
            "duracao": _duration(d["started_at"], d["finished_at"]), "erro": _tail(d["log"]),
            "quantidade": str(payload.get("count") or 1),
            "versoes": ", ".join(str(x) for x in payload.get("releases") or [d["release_label"]]),
            "motivo": payload.get("reason") or d["override_reason"] or "",
        }
        return Context(v, {"request_id": d["request_id"], "target_database_id": d["target_database_id"]},
                       requester, actor, {"scope": d["scope"], "environment": d["environment"], "kind": d["kind"]})
    if group == "drift":
        t = conn.execute("SELECT id, client, environment FROM target_databases WHERE id = %s",
                         (ev["target_database_id"],)).fetchone()
        if t is None:
            return None
        color, items, reason = None, [], ""
        if ev["drift_check_id"]:
            c = conn.execute("SELECT color, items, log, requested_by FROM drift_checks WHERE id = %s",
                             (ev["drift_check_id"],)).fetchone()
            if c:
                color, items = c["color"], c["items"] or []
                actor = actor or _user(conn, c["requested_by"])
                reason = _tail(c["log"])
        if ev["drift_fix_id"]:
            f = conn.execute("SELECT reason, decided_by, drift_check_id FROM drift_fixes WHERE id = %s",
                             (ev["drift_fix_id"],)).fetchone()
            if f:
                reason = f["reason"] or ""
                actor = actor or _user(conn, f["decided_by"])
                if not items and f["drift_check_id"]:
                    c = conn.execute("SELECT color, items FROM drift_checks WHERE id = %s",
                                     (f["drift_check_id"],)).fetchone()
                    if c:
                        color, items = c["color"], c["items"] or []
        n = len(items)
        v = {"banco": f"{t['client']} · {t['environment']}", "ambiente": t["environment"], "escopo": t["client"],
             "cor": {"yellow": "amarelo", "red": "vermelho", "ok": "verde"}.get(color or "", ""),
             "diferencas": "1 diferença" if n == 1 else f"{n} diferenças", "quem_fez": mention(actor),
             "motivo": reason, "erro": reason}
        return Context(v, {"target_database_id": t["id"]}, None, actor,
                       {"scope": t["client"], "environment": t["environment"], "color": color})
    if group == "users":
        subject = _user(conn, ev["subject_user_id"])
        if subject is None:
            return None
        changes = payload.get("changes") or []
        v = {"usuario": mention(subject), "quem_fez": mention(actor),
             "mudancas": "\n".join(f"{c['field']}: {c['old']} → {c['new']}" for c in changes)}
        return Context(v, {}, None, actor, {})
    return None
