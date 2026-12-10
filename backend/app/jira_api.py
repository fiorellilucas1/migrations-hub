"""As chamadas ao Jira da FENG (API REST v3, Jira Cloud). Só leitura: o hub nunca escreve no Jira.

Duas formas de falar com o Jira, com o mesmo cliente:
- a conta de cada pessoa (OAuth 2.0 da Atlassian): `https://api.atlassian.com/ex/jira/<cloud_id>` com Bearer;
- a conta de serviço do hub (`HUB_JIRA_EMAIL` e `HUB_JIRA_API_TOKEN`): o próprio site, com Basic auth. Só confere a
  demanda colada por quem ainda não conectou a conta.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

TIMEOUT = 10.0
PAGE_SIZE = 20
FIELDS = ["summary", "status", "issuetype", "project", "updated"]
KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]+-[0-9]+$")
_KEY_IN_TEXT = re.compile(r"\b([A-Za-z][A-Za-z0-9_]+-[0-9]+)\b")
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_PROJECT_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{1,9}$")
# Ícones que o hub busca no Jira para mostrar na tela (ícone do tipo da demanda), e mais nada.
ICON_PATHS = ("/rest/api/2/universal_avatar/view/type/issuetype/", "/rest/api/3/universal_avatar/view/type/issuetype/",
              "/images/icons/issuetypes/", "/secure/viewavatar")


# Fotos de perfil que o hub busca para a tela: só destes endereços, por https (são públicas, sem token).
AVATAR_HOSTS = re.compile(r"^(avatar-management--avatars\.[a-z0-9-]+\.prod\.public\.atl-paas\.net|"
                          r"(secure|www)\.gravatar\.com)$")
DETAIL_FIELDS = FIELDS + ["created", "description", "priority", "assignee", "reporter", "labels", "parent",
                          "issuelinks"]
COMMENTS_MAX = 20
CHILDREN_MAX = 100


def level(itype: dict[str, Any] | None) -> int:
    """O nível da demanda na hierarquia do Jira: 0 é a demanda comum, -1 a subtarefa, e de 1 para cima os que
    agrupam (Epic é 1; no Jira da FENG há TECH - Story 1, TECH Epic 2 e TECH Initiative 3)."""
    itype = itype or {}
    if isinstance(itype.get("hierarchyLevel"), int):
        return itype["hierarchyLevel"]
    return 1 if re.search(r"epic|épico", itype.get("name") or "", re.I) else 0


def avatar_url(url: str | None) -> str | None:
    """A foto, se é de um endereço que o hub aceita buscar."""
    if not url:
        return None
    parts = urlsplit(url)
    return url if parts.scheme == "https" and AVATAR_HOSTS.match(parts.hostname or "") else None


def person(user: dict[str, Any] | None) -> dict[str, Any] | None:
    if not user:
        return None
    return {"name": user.get("displayName") or "", "avatar": avatar_url((user.get("avatarUrls") or {}).get("48x48"))}


class JiraError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"{status} {message}".strip())
        self.status = status


def parse_ref(text: str) -> str | None:
    """A chave da demanda num texto colado: a chave (db-312), o link da demanda (…/browse/DB-312) ou um link de
    quadro/busca com `selectedIssue=DB-312`. None se não há chave."""
    text = (text or "").strip()
    if KEY_RE.match(text):
        return text.upper()
    if text.lower().startswith(("http://", "https://")):
        parts = urlsplit(text)
        selected = parse_qs(parts.query).get("selectedIssue")
        if selected and KEY_RE.match(selected[0]):
            return selected[0].upper()
        m = re.search(r"/(?:browse|issues?)/([A-Za-z][A-Za-z0-9_]+-[0-9]+)(?:[/?#]|$)", parts.path + "/")
        if m:
            return m.group(1).upper()
    return None


def _quote(word: str) -> str:
    return word.replace("\\", "").replace('"', "")


def search_jql(q: str, *, mine: bool, exclude: str | None = None, with_project: bool = True,
               field: str = "summary") -> str:
    """O JQL da busca do modal.

    - "Suas demandas" (`mine`): o que está com a pessoa (responsável, relator ou observador), fora as concluídas.
    - Busca em tudo sem texto: as que a pessoa abriu por último no Jira.
    - Com texto: cada palavra como prefixo no título (`telef` acha "Telefone…"); `field="text"` procura também na
      descrição e nos comentários. `COB-` (com o hífen) é o projeto COB; `COB` sozinho traz o projeto e os títulos.
    - Ordem: as que a pessoa viu por último no Jira, depois as que mudaram por último (como a busca rápida do Jira).
    """
    raw = (q or "").strip()
    only_project = with_project and bool(re.match(r"^[A-Za-z][A-Za-z0-9_]{1,9}-$", raw))
    words = [w for w in (_quote(w) for w in _WORD.findall(raw)) if w][:6]
    terms = " AND ".join(f'{field} ~ "{w}*"' for w in words)
    if only_project:
        terms = f'project = "{words[0].upper()}"'
    elif words and with_project and len(words) == 1 and _PROJECT_KEY.match(words[0]):
        terms = f'(project = "{words[0].upper()}" OR {terms})'
    where = []
    if mine:
        where.append("(assignee = currentUser() OR reporter = currentUser() OR watcher = currentUser())")
        where.append("statusCategory != Done")
    if terms:
        where.append(terms)
    if exclude:
        where.append(f'key != "{exclude}"')
    if not mine and not terms:
        where.append("issuekey IN issueHistory()")
    return " AND ".join(where) + " ORDER BY lastViewed DESC, updated DESC"


class Jira:
    """`api_base`: para onde vão as chamadas (o site, ou api.atlassian.com/ex/jira/<cloud>); `site_url`: o endereço
    do Jira que as pessoas abrem (os links das demandas)."""

    def __init__(self, api_base: str, site_url: str, http: httpx.Client, *, bearer: str | None = None,
                 basic: tuple[str, str] | None = None):
        self.base = api_base.rstrip("/")
        self.site = site_url.rstrip("/")
        self.http = http
        self.headers = {"Accept": "application/json"}
        self.auth = httpx.BasicAuth(*basic) if basic else None
        if bearer:
            self.headers["Authorization"] = f"Bearer {bearer}"

    def _send(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None,
              accept: str | None = None) -> httpx.Response:
        headers = {**self.headers, **({"Accept": accept} if accept else {})}
        r = self.http.request(method, f"{self.base}{path}", params=params, json=body, auth=self.auth, headers=headers)
        if r.status_code >= 400:
            try:
                data = r.json()
                msgs = data.get("errorMessages") or list((data.get("errors") or {}).values())
                message = "; ".join(str(m) for m in msgs)
            except (ValueError, AttributeError):
                message = ""
            raise JiraError(r.status_code, message)
        return r

    def _call(self, method: str, path: str, **kw: Any) -> dict:
        r = self._send(method, path, **kw)
        return r.json() if r.content else {}

    def url(self, key: str) -> str:
        return f"{self.site}/browse/{key}"

    def _out(self, issue: dict[str, Any]) -> dict[str, Any]:
        f = issue.get("fields") or {}
        status = f.get("status") or {}
        itype = f.get("issuetype") or {}
        project = f.get("project") or {}
        icon = urlsplit(itype.get("iconUrl") or "")
        # pela api.atlassian.com o endereço vem com /ex/jira/<cloud>; o hub guarda só o caminho no Jira
        icon_path = re.sub(r"^/ex/jira/[^/]+", "", icon.path) + (f"?{icon.query}" if icon.query else "")
        return {
            "key": issue["key"],
            "summary": f.get("summary") or "",
            "type": itype.get("name"),
            # o ícone do tipo, como o Jira mostra; a tela pega por GET /jira/icon?path=
            "type_icon": icon_path if icon_path.startswith(ICON_PATHS) else None,
            "status": status.get("name"),
            # new (a fazer), indeterminate (em andamento) ou done: dá a cor do status na tela
            "status_category": (status.get("statusCategory") or {}).get("key"),
            "project": project.get("name"),
            "project_key": project.get("key"),
            "updated": f.get("updated"),
            "url": self.url(issue["key"]),
        }

    def myself(self) -> dict[str, Any]:
        return self._call("GET", "/rest/api/3/myself")

    def issue(self, key: str) -> dict[str, Any] | None:
        """A demanda pela chave, ou None se não existe (ou a conta não enxerga)."""
        try:
            return self._out(self._call("GET", f"/rest/api/3/issue/{key.upper()}",
                                        params={"fields": ",".join(FIELDS)}))
        except JiraError as e:
            if e.status == 404:
                return None
            raise

    def page(self, jql: str, cursor: str | None = None, limit: int = PAGE_SIZE) -> tuple[list[dict], str | None]:
        body: dict[str, Any] = {"jql": jql, "fields": FIELDS, "maxResults": limit}
        if cursor:
            body["nextPageToken"] = cursor
        data = self._call("POST", "/rest/api/3/search/jql", body=body)
        return [self._out(i) for i in data.get("issues") or []], data.get("nextPageToken") or None

    def search(self, q: str, *, mine: bool = False, cursor: str | None = None) -> dict[str, Any]:
        """Uma página da busca do modal: `{items, next}`; `next` vai de volta em `cursor` para a página seguinte.
        Chave digitada: a demanda vem primeiro (só na primeira página) e depois o resto da busca. Link colado: só a
        demanda do link."""
        key = parse_ref(q)
        exact = self.issue(key) if key and not cursor else None
        if key and q.strip().lower().startswith(("http://", "https://")):
            return {"items": [exact] if exact else [], "next": None}
        # Primeiro no título; sem nada no título, no texto todo (descrição e comentários). O cursor diz qual das duas.
        field = "text" if cursor and cursor.startswith("t:") else "summary"
        token = cursor[2:] if cursor and cursor.startswith("t:") else cursor
        items, nxt = self._page_or_text(q, mine, key, field, token)
        if not items and not cursor and field == "summary" and _WORD.search(q or "") and not exact:
            field = "text"
            items, nxt = self._page_or_text(q, mine, key, field, None)
        if nxt and field == "text":
            nxt = f"t:{nxt}"
        return {"items": ([exact] if exact else []) + items, "next": nxt}

    def _page_or_text(self, q: str, mine: bool, key: str | None, field: str,
                      cursor: str | None) -> tuple[list[dict], str | None]:
        try:
            return self.page(search_jql(q, mine=mine, exclude=key, field=field), cursor)
        except JiraError as e:
            # `project = "COB"` falha quando não existe projeto COB: busca de novo só pelas palavras.
            if e.status != 400:
                raise
            return self.page(search_jql(q, mine=mine, exclude=key, with_project=False, field=field), cursor)

    def details(self, key: str) -> dict[str, Any] | None:
        """A demanda inteira para a gaveta dos detalhes: campos, descrição (ADF, o formato de documento do Jira),
        os últimos comentários, o épico de que ela faz parte e, se ela é um épico, as demandas dele."""
        try:
            raw = self._call("GET", f"/rest/api/3/issue/{key.upper()}", params={"fields": ",".join(DETAIL_FIELDS)})
        except JiraError as e:
            if e.status == 404:
                return None
            raise
        f = raw.get("fields") or {}
        out = self._out(raw)
        out.update({
            "description": f.get("description"),
            "priority": (f.get("priority") or {}).get("name"),
            "assignee": person(f.get("assignee")),
            "reporter": person(f.get("reporter")),
            "labels": f.get("labels") or [],
            "created": f.get("created"),
            "epic": None,
            "children": None,
            "comments": self.comments(out["key"]),
        })
        own = level(f.get("issuetype"))
        if own >= 1:
            out["children"] = self.children(out["key"])
        out["epic"] = self._epic_of(f, own)
        return out

    def _epic_of(self, f: dict[str, Any], own: int) -> dict[str, Any] | None:
        """O épico de que a demanda faz parte: o pai, se ele agrupa; senão a primeira demanda ligada que está acima
        na hierarquia (no Jira da FENG as demandas costumam ficar ligadas ao épico por "Atende / Atendido por", não
        como filhas)."""
        parent = f.get("parent")
        if parent and level((parent.get("fields") or {}).get("issuetype")) > max(own, 0):
            return self._out(parent)
        for link in f.get("issuelinks") or []:
            other = link.get("inwardIssue") or link.get("outwardIssue")
            if other and level((other.get("fields") or {}).get("issuetype")) > max(own, 0):
                return self._out(other)
        return None

    def comments(self, key: str) -> list[dict[str, Any]]:
        data = self._call("GET", f"/rest/api/3/issue/{key}/comment",
                          params={"orderBy": "-created", "maxResults": str(COMMENTS_MAX)})
        return [{"author": person(c.get("author")), "created": c.get("created"), "body": c.get("body")}
                for c in data.get("comments") or []]

    def children(self, key: str) -> dict[str, Any]:
        """As demandas do épico: as filhas e as ligadas a ele, com quantas em cada categoria de status."""
        body = {"jql": f'parent = "{key}" OR issue in linkedIssues("{key}") ORDER BY created ASC',
                "fields": FIELDS + ["assignee"], "maxResults": CHILDREN_MAX}
        data = self._call("POST", "/rest/api/3/search/jql", body=body)
        items = []
        for i in data.get("issues") or []:
            item = self._out(i)
            item["assignee"] = person((i.get("fields") or {}).get("assignee"))
            items.append(item)
        count = lambda cat: sum(1 for i in items if i["status_category"] == cat)  # noqa: E731
        done, progress = count("done"), count("indeterminate")
        return {"items": items, "total": len(items), "done": done, "in_progress": progress,
                "todo": len(items) - done - progress, "more": bool(data.get("nextPageToken"))}

    def icon(self, path: str) -> tuple[bytes, str]:
        if not path.startswith(ICON_PATHS) or ".." in path:
            raise JiraError(400, "ícone fora do Jira")
        r = self._send("GET", path, accept="image/*")
        kind = r.headers.get("content-type", "").split(";")[0].strip()
        if not kind.startswith("image/"):
            raise JiraError(502, "o Jira não devolveu uma imagem")
        return r.content, kind


def fetch_avatar(http: httpx.Client, url: str, max_bytes: int = 512 * 1024) -> tuple[bytes, str]:
    """Baixa uma foto de perfil, sem seguir redirecionamento. Quem não tem foto no Gravatar vem com a imagem padrão
    (as iniciais, da Atlassian) em `d=`: o hub pede ao Gravatar com `d=404` e, sem foto lá, busca a padrão direto."""
    if not avatar_url(url):
        raise JiraError(400, "foto fora dos endereços da Atlassian")
    parts = urlsplit(url)
    fallback = None
    if (parts.hostname or "").endswith("gravatar.com"):
        query = parse_qs(parts.query)
        fallback = avatar_url((query.pop("d", None) or [None])[0])
        query["d"] = ["404"]
        url = parts._replace(query=urlencode(query, doseq=True)).geturl()
    r = http.get(url, timeout=TIMEOUT, follow_redirects=False, headers={"Accept": "image/*"})
    if r.status_code == 404 and fallback:
        r = http.get(fallback, timeout=TIMEOUT, follow_redirects=False, headers={"Accept": "image/*"})
    if r.status_code != 200:
        raise JiraError(r.status_code if r.status_code == 404 else 502, "foto indisponível")
    kind = r.headers.get("content-type", "").split(";")[0].strip()
    if not kind.startswith("image/") or len(r.content) > max_bytes:
        raise JiraError(502, "a resposta não é uma foto")
    return r.content, kind
