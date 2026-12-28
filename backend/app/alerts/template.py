"""O formato de uma regra de alerta e a validação ao salvar (a tela mostra os erros campo a campo).

Template (notify.alert_rules.template):
- layout: `v2` (layout novo do Discord, Components V2) ou `embed` (layout antigo);
- color: a barra de cor (0xRRGGBB) ou null; emoji: `{unicode}` ou `{id, name, animated}` (do servidor) ou null;
- content: texto acima do card (é onde as menções notificam no layout antigo);
- title, title_link (um link do evento), author (só no antigo), description;
- details: `{kind: field|text|quote|code, name, value, inline}`; thumbnail e image: URL https;
- footer: `{text, timestamp}`; item: a linha de cada item nos eventos em lista; buttons: `{label, emoji, link|url}`.

Os textos aceitam `{{variável}}` do evento (catalog.py); variável que o evento não tem é erro ao salvar.
"""
from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .catalog import BY_KEY, FILTERS, LINKS, var_keys
from .render import placeholders

SNOWFLAKE = r"^[0-9]{5,25}$"
URLISH = re.compile(r"^(https://\S+|\{\{\s*[a-z_][a-z0-9_.]*\s*\}\}\S*)$")


class Emoji(BaseModel):
    unicode: str | None = Field(default=None, max_length=16)
    id: str | None = Field(default=None, pattern=SNOWFLAKE)
    name: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_]{2,32}$")
    animated: bool = False

    @model_validator(mode="after")
    def one_kind(self):
        if bool(self.unicode) == bool(self.id):
            raise ValueError("emoji: use um emoji (unicode) ou um emoji do servidor (id e name)")
        if self.id and not self.name:
            raise ValueError("emoji do servidor precisa do name")
        return self


class Detail(BaseModel):
    kind: Literal["field", "text", "quote", "code"] = "field"
    name: str = Field(default="", max_length=256)
    value: str = Field(default="", max_length=1024)
    inline: bool = False


class Footer(BaseModel):
    text: str = Field(default="Hub de Migrations", max_length=2048)
    timestamp: bool = True


class Button(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    emoji: Emoji | None = None
    link: str = ""
    url: str = Field(default="", max_length=512)

    @model_validator(mode="after")
    def target(self):
        if bool(self.link) == bool(self.url):
            raise ValueError(f"botão {self.label!r}: escolha um link do evento ou uma URL fixa")
        if self.url and not self.url.startswith("https://"):
            raise ValueError(f"botão {self.label!r}: a URL precisa começar com https://")
        return self


class Template(BaseModel):
    layout: Literal["v2", "embed"] = "v2"
    color: int | None = Field(default=None, ge=0, le=0xFFFFFF)
    emoji: Emoji | None = None
    content: str = Field(default="", max_length=2000)
    title: str = Field(default="", max_length=256)
    title_link: str = ""
    author: str = Field(default="", max_length=256)
    description: str = Field(default="", max_length=4000)
    details: list[Detail] = Field(default_factory=list, max_length=25)
    thumbnail: str = Field(default="", max_length=1000)
    image: str = Field(default="", max_length=1000)
    footer: Footer = Field(default_factory=Footer)
    item: str = Field(default="", max_length=1000)
    buttons: list[Button] = Field(default_factory=list, max_length=5)

    @field_validator("thumbnail", "image")
    @classmethod
    def https(cls, v: str) -> str:
        v = v.strip()
        if v and not URLISH.match(v):
            raise ValueError("a imagem precisa ser uma URL https:// (ou uma variável)")
        return v

    @model_validator(mode="after")
    def something(self):
        if not (self.title.strip() or self.description.strip() or self.content.strip() or self.details):
            raise ValueError("a mensagem está vazia: preencha pelo menos o título ou a descrição")
        return self


class Conditions(BaseModel):
    scopes: list[str] = Field(default_factory=list, max_length=50)
    environments: list[Literal["dev", "stg", "prod"]] = Field(default_factory=list)
    kinds: list[Literal["apply", "rollback"]] = Field(default_factory=list)
    colors: list[Literal["yellow", "red"]] = Field(default_factory=list)
    skip_self: bool = False
    requester_without_merge: bool = False


class RuleIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    event: str
    enabled: bool = True
    conditions: Conditions = Field(default_factory=Conditions)
    channel_id: str | None = Field(default=None, pattern=SNOWFLAKE)
    role_ids: list[str] = Field(default_factory=list, max_length=20)
    user_ids: list[int] = Field(default_factory=list, max_length=50)
    mention_user_ids: list[int] = Field(default_factory=list, max_length=50)
    dm_requester: bool = False
    dm_actor: bool = False
    template: Template
    params: dict[str, float] = Field(default_factory=dict)

    @field_validator("role_ids")
    @classmethod
    def roles(cls, v: list[str]) -> list[str]:
        if any(not re.match(SNOWFLAKE, r) for r in v):
            raise ValueError("cargo inválido")
        return list(dict.fromkeys(v))

    @field_validator("user_ids", "mention_user_ids")
    @classmethod
    def unique(cls, v: list[int]) -> list[int]:
        return list(dict.fromkeys(v))

    @model_validator(mode="after")
    def coherent(self):
        ev = BY_KEY.get(self.event)
        if ev is None:
            raise ValueError(f"evento desconhecido: {self.event}")
        errors: list[str] = []
        if not (self.channel_id or self.user_ids or self.dm_requester or self.dm_actor):
            errors.append("escolha pelo menos um destino: um canal ou alguém para receber DM")
        if (self.role_ids or self.mention_user_ids) and not self.channel_id:
            errors.append("marcar cargo ou pessoa precisa de um canal")
        if self.dm_requester and not ev.has_requester:
            errors.append("este evento não tem quem pediu")
        if self.dm_actor and not ev.has_actor:
            errors.append("este evento não tem quem fez")
        used = {k for k, v in self.conditions.model_dump().items() if v}
        extra = used - set(ev.filters)
        if extra:
            errors.append(f"filtro que este evento não tem: {', '.join(sorted(extra))}")
        t = self.template
        links = set(ev.links)
        if t.title_link and t.title_link not in links:
            errors.append(f"link do título que este evento não tem: {t.title_link}")
        for b in t.buttons:
            if b.link and b.link not in links:
                errors.append(f"botão {b.label!r}: link que este evento não tem ({b.link})")
        if t.item and not ev.item_vars:
            errors.append("linha de item só existe nos eventos em lista")
        known = var_keys(ev)
        texts = [t.content, t.title, t.author, t.description, t.thumbnail, t.image, t.footer.text,
                 *(d.name for d in t.details), *(d.value for d in t.details), *(b.label for b in t.buttons)]
        unknown = set().union(*(placeholders(x) for x in texts)) - known
        if t.item:
            unknown |= placeholders(t.item) - known - {v.key for v in ev.item_vars}
        if unknown:
            errors.append("variável que este evento não tem: " + ", ".join("{{" + u + "}}" for u in sorted(unknown)))
        if ev.periodic and self.params.get("stale_hours", 6) <= 0:
            errors.append("as horas úteis do lembrete precisam ser maiores que zero")
        if errors:
            raise ValueError("; ".join(errors))
        return self


assert set(FILTERS) == set(Conditions.model_fields), "filtros do catálogo e de Conditions divergem"
assert all(k in LINKS for e in BY_KEY.values() for k in e.links)
