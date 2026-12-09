"""Alertas: a montagem da mensagem do Discord (app.alerts.render) e a validação de uma regra (app.alerts.template).
Puro, sem banco nem Discord."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.alerts import catalog, engine, render as r
from app.alerts.template import RuleIn

NOW = datetime(2026, 12, 8, 15, tzinfo=timezone.utc)
STAMP = int(NOW.timestamp())
FOOT = f"-# Hub de Migrations · <t:{STAMP}:d> às <t:{STAMP}:t>"
URL = "https://hub.exemplo/requests/7"


def tpl(**over):
    return {"layout": "v2", "color": 255, "emoji": None, "content": "", "title": "Título", "title_link": "", "author": "",
            "description": "", "details": [], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations",
            "timestamp": True}, "item": "", "buttons": [], **over}


def box(m):
    return next(c for c in m["components"] if c["type"] == r.CONTAINER)


def body(m):
    return box(m)["components"]


# --- pedaços -----------------------------------------------------------------

def test_variaveis_trocadas_so_uma_vez_e_desconhecida_fica_como_esta():
    assert r.fill("a {{x}} e {{ y.z }} e {{nao}}", {"x": "1", "y.z": "2"}) == "a 1 e 2 e {{nao}}"
    assert r.fill("{{a}}", {"a": "{{b}}", "b": "x"}) == "{{b}}"            # o valor de quem pediu não vira variável
    assert r.fill("", {}) == "" and r.fill(None, {}) == ""
    assert r.placeholders("{{a}} {{ b.c }} {A}") == {"a", "b.c"}


def test_cut_respeita_o_limite_com_reticencias():
    assert r.cut("abc", 3) == "abc"
    assert r.cut("abcd", 3) == "ab…" and len(r.cut("x" * 5000, 4096)) == 4096


def test_bloco_de_codigo_nao_fecha_com_crases_do_texto_e_corta():
    assert r.code("a ``` b") == "```\na ''' b\n```"
    assert len(r.code("x" * 5000)) <= 1000 + len("```\n\n```")


def test_citacao_vira_uma_linha_com_sinal_por_linha():
    assert r.quote("a\nb") == "> a\n> b"
    assert r.quote("") == "> "
    assert len(r.quote("x\n" * 2000)) <= 1024


def test_endereco_absoluto_so_com_url_publica():
    assert r.absolute("https://h", "/x") == "https://h/x" and r.absolute("http://h", "/x") == "http://h/x"
    assert r.absolute("", "/x") is None and r.absolute("hub", "/x") is None


def test_emoji_unicode_e_do_servidor():
    assert r.emoji_text({"unicode": "✅"}) == "✅"
    assert r.emoji_text({"id": "5", "name": "ok"}) == "<:ok:5>"
    assert r.emoji_text({"id": "5", "name": "ok", "animated": True}) == "<a:ok:5>"
    assert r.emoji_text(None) == ""
    assert r.emoji_obj({"unicode": "✅"}) == {"name": "✅"}
    assert r.emoji_obj({"id": "5", "name": "ok"}) == {"id": "5", "name": "ok", "animated": False}
    assert r.emoji_obj({}) is None


def test_botoes_de_link_sem_endereco_saem_e_o_rotulo_e_cortado():
    row = r.buttons([("Abrir", "https://h/x", {"unicode": "🔗"}), ("Sem link", None, None), ("y" * 100, "https://h/y", None)])
    [only] = row
    assert only["type"] == r.ROW
    a, c = only["components"]
    assert (a["style"], a["url"], a["emoji"]) == (5, "https://h/x", {"name": "🔗"})
    assert len(c["label"]) == 80 and "emoji" not in c
    assert r.buttons([("x", None, None)]) == []


def test_rodape_com_data_e_hora_do_alerta():
    assert r.footer_line("Hub de Migrations", True, NOW) == FOOT
    assert r.footer_line("Hub", False, NOW) == "-# Hub"
    assert r.footer_line("", True, NOW) == f"-# <t:{STAMP}:d> às <t:{STAMP}:t>"
    assert r.footer_line("  ", False, NOW) == ""


# --- layout novo (v2) --------------------------------------------------------

def test_v2_titulo_com_link_emoji_descricao_detalhes_e_rodape():
    t = tpl(emoji={"unicode": "✅"}, title="#{{id}} · {{t}}", title_link="requisicao", description="  Feito  \n  de novo ",
            details=[{"kind": "field", "name": "Escopo", "value": "`{{s}}`", "inline": True},
                     {"kind": "field", "name": "Versão", "value": "3", "inline": True},
                     {"kind": "code", "name": "Erro", "value": "{{e}}"},
                     {"kind": "quote", "name": "Motivo", "value": "porque"},
                     {"kind": "text", "name": "ignorado", "value": "texto solto"},
                     {"kind": "field", "name": "Vazio", "value": " "}])
    m = r.render(t, {"id": "7", "t": "Criar tabela", "s": "vendas", "e": "boom"}, {"requisicao": URL}, NOW)
    assert m["flags"] == r.COMPONENTS_V2 and m["allowed_mentions"] == {"parse": []}
    assert box(m)["accent_color"] == 255
    texts = [c["content"] for c in body(m) if c["type"] == r.TEXT]
    assert texts == [f"### ✅ [#7 · Criar tabela]({URL})\nFeito\nde novo",
                     "**Escopo** `vendas` · **Versão** 3",                    # campos lado a lado viram uma linha
                     "**Erro**\n```\nboom\n```", "**Motivo**\n> porque", "texto solto", FOOT]
    assert body(m)[-2] == r.DIVIDER


def test_v2_colchete_no_titulo_nao_quebra_o_link_e_sem_link_fica_texto():
    m = r.render(tpl(title="[TESTE] {{x}}", title_link="requisicao"), {"x": "índice"}, {"requisicao": URL}, NOW)
    assert body(m)[0]["content"] == f"### [\\[TESTE\\] índice]({URL})"
    m = r.render(tpl(title="[TESTE]", title_link="requisicao"), {}, {"requisicao": None}, NOW)  # sem HUB_PUBLIC_URL
    assert body(m)[0]["content"] == "### \\[TESTE\\]"


def test_v2_titulo_comprido_e_cortado_e_sem_cor_nao_leva_barra():
    m = r.render(tpl(title="t" * 500, color=None), {}, {}, NOW)
    assert len(body(m)[0]["content"]) == len("### ") + 200 and "accent_color" not in box(m)


def test_v2_botoes_do_catalogo_e_url_fixa_so_https():
    t = tpl(buttons=[{"label": "Abrir {{x}}", "link": "requisicao", "url": "", "emoji": {"unicode": "🔗"}},
                     {"label": "Docs", "link": "", "url": "https://docs.exemplo/a"},
                     {"label": "Fila", "link": "fila", "url": ""}])
    m = r.render(t, {"x": "pedido"}, {"requisicao": URL, "fila": None}, NOW)
    row = m["components"][-1]["components"]
    assert [(b["label"], b["url"]) for b in row] == [("Abrir pedido", URL), ("Docs", "https://docs.exemplo/a")]
    assert row[0]["emoji"] == {"name": "🔗"}                       # "Fila" saiu: sem URL pública não há endereço


def test_v2_miniatura_vira_secao_e_imagem_vira_galeria_so_com_https():
    m = r.render(tpl(thumbnail="https://img/{{n}}.png", image="https://img/g.png"), {"n": "a"}, {}, NOW)
    section = body(m)[0]
    assert section["type"] == r.SECTION and section["accessory"] == {"type": r.THUMBNAIL, "media": {"url": "https://img/a.png"}}
    assert {"type": r.GALLERY, "items": [{"media": {"url": "https://img/g.png"}}]} in body(m)
    m = r.render(tpl(thumbnail="http://img/a.png", image="javascript:x"), {}, {}, NOW)
    assert all(c["type"] in (r.TEXT, r.DIVIDER_T) for c in body(m))


def test_v2_sem_rodape_e_texto_acima_do_bloco():
    m = r.render(tpl(content="<@&9> oi", footer={"text": "", "timestamp": False}), {}, {}, NOW)
    assert m["components"][0] == {"type": r.TEXT, "content": "<@&9> oi"}
    assert [c["type"] for c in body(m)] == [r.TEXT]               # nem divisória nem rodapé


def test_linha_de_teste_no_alto_nos_dois_layouts():
    m = r.render(tpl(content="oi"), {}, {}, NOW, test=True)
    assert [c["content"] for c in m["components"] if c["type"] == r.TEXT] == [r.TEST_LINE, "oi"]
    e = r.render(tpl(layout="embed", content="oi"), {}, {}, NOW, test=True)
    assert e["content"] == f"{r.TEST_LINE}\noi"
    assert "content" not in r.render(tpl(layout="embed"), {}, {}, NOW)
    assert r.TEST_LINE.startswith("-# ")


def test_v2_lista_de_itens_com_abrir_e_mais_n():
    t = tpl(item="`#{{requisicao.id}}` {{requisicao.titulo}}")
    items = [({"requisicao.id": str(i), "requisicao.titulo": f"t{i}"}, f"https://h/requests/{i}" if i != 2 else None)
             for i in range(14)]
    m = r.render(t, {}, {}, NOW, items=items, more=4)
    parts = body(m)
    sections = [c for c in parts if c["type"] == r.SECTION]
    assert len(sections) == 9 and sum(1 for c in parts if c["type"] == r.TEXT and c["content"].startswith("`#")) == 1
    assert sections[0]["components"][0]["content"] == "`#0` t0"
    assert sections[0]["accessory"] == {"type": r.BUTTON, "style": 5, "label": "Abrir", "url": "https://h/requests/0"}
    assert any(c.get("content") == "-# e mais 4 na fila" for c in parts)   # o item 2, sem link, é texto solto (10 no total)
    assert parts[1] == r.DIVIDER
    assert not any("`#10`" in str(c) for c in parts)                        # só os 10 primeiros

    def count(cs):
        return sum(1 + count(c.get("components", [])) + ("accessory" in c) for c in cs)
    assert count(m["components"]) <= 40                                      # o limite do Discord no layout novo


def test_v2_lista_sem_mais_nao_tem_resumo():
    m = r.render(tpl(item="x"), {}, {}, NOW, items=[({}, None)])
    assert not any("e mais" in str(c) for c in body(m))


# --- layout antigo (embed) ---------------------------------------------------

def test_embed_completo():
    t = tpl(layout="embed", emoji={"id": "5", "name": "ok", "animated": True}, author="{{a}}", title="T {{x}}",
            title_link="requisicao", description="desc", thumbnail="https://i/t.png", image="https://i/g.png",
            details=[{"kind": "field", "name": "N", "value": "v", "inline": True},
                     {"kind": "code", "name": "", "value": "c"}],
            content="<@1>", buttons=[{"label": "Abrir", "link": "requisicao", "url": ""}])
    m = r.render(t, {"a": "Hub", "x": "1"}, {"requisicao": URL}, NOW, allowed_mentions={"parse": [], "users": ["1"]})
    assert m["content"] == "<@1>" and m["allowed_mentions"] == {"parse": [], "users": ["1"]}
    [e] = m["embeds"]
    assert e == {"color": 255, "author": {"name": "Hub"}, "title": "<a:ok:5> T 1", "url": URL, "description": "desc",
                 "fields": [{"name": "N", "value": "v", "inline": True},
                            {"name": "​", "value": "```\nc\n```", "inline": False}],
                 "thumbnail": {"url": "https://i/t.png"}, "image": {"url": "https://i/g.png"},
                 "footer": {"text": "Hub de Migrations"}, "timestamp": NOW.isoformat()}
    assert m["components"][0]["components"][0]["url"] == URL


def test_embed_lista_de_itens():
    t = tpl(layout="embed", description="Parados", item="{{n}}")
    m = r.render(t, {}, {}, NOW, items=[({"n": "a"}, "https://h/a"), ({"n": "b"}, None)], more=3)
    assert m["embeds"][0]["description"] == "Parados\n\na · [Abrir](https://h/a)\nb\n-# e mais 3"


# --- o catálogo e as amostras ------------------------------------------------

def test_amostra_de_cada_evento_renderiza_nos_dois_layouts():
    for ev in catalog.EVENTS:
        keys = sorted(catalog.var_keys(ev))
        t = tpl(title="{{%s}}" % keys[0], description=" ".join("{{%s}}" % k for k in keys),
                title_link=ev.links[0], item=" ".join("{{%s}}" % v.key for v in ev.item_vars))
        ctx = engine.sample_context(ev)
        links = engine.links_for(ev, ctx.ids, "https://h")
        items = engine.sample_items(ev, "https://h")
        for layout in ("v2", "embed"):
            m = r.render({**t, "layout": layout}, ctx.vars, links, NOW, items=items)
            assert "{{" not in str(m), ev.key


def test_links_sem_url_publica_ficam_sem_endereco():
    ev = catalog.BY_KEY["request.approved"]
    assert engine.links_for(ev, {"request_id": 7}, "")["requisicao"] is None
    assert engine.links_for(ev, {"request_id": 7}, "https://h")["corrigir"] == "https://h/requests/7/edit"
    assert engine.links_for(catalog.BY_KEY["deploy.failed"], {"request_id": 7}, "https://h")["banco"] is None  # falta o id


# --- validação da regra ------------------------------------------------------

def rule(**over):
    base = {"name": "Regra", "event": "request.approved", "channel_id": "900000000000000001",
            "template": {"title": "#{{requisicao.id}} {{requisicao.titulo}}"}}
    return RuleIn(**{**base, **over})


def tmpl(**over):
    return {"title": "Título", **over}


def test_regra_valida_vem_com_os_padroes():
    ru = rule()
    assert ru.enabled and ru.template.layout == "v2" and ru.template.footer.text == "Hub de Migrations"
    assert ru.template.footer.timestamp and ru.params == {} and ru.conditions.scopes == []


def test_repetidos_saem_das_listas():
    ru = rule(role_ids=["800000000000000001", "800000000000000001"], user_ids=[2, 1, 2], mention_user_ids=[3, 3])
    assert (ru.role_ids, ru.user_ids, ru.mention_user_ids) == (["800000000000000001"], [2, 1], [3])


@pytest.mark.parametrize("over, message", [
    ({"event": "request.inventado"}, "evento desconhecido"),
    ({"channel_id": None}, "escolha pelo menos um destino"),
    ({"channel_id": "123"}, "String should match"),
    ({"channel_id": None, "role_ids": ["800000000000000001"], "dm_requester": True}, "precisa de um canal"),
    ({"channel_id": None, "mention_user_ids": [1], "dm_requester": True}, "precisa de um canal"),
    ({"role_ids": ["abc"]}, "cargo inválido"),
    ({"event": "drift.detected", "dm_requester": True}, "não tem quem pediu"),
    ({"event": "request.created", "dm_actor": True}, "não tem quem fez"),
    ({"conditions": {"environments": ["prod"]}}, "filtro que este evento não tem: environments"),
    ({"event": "drift.detected", "conditions": {"skip_self": True}}, "filtro que este evento não tem: skip_self"),
    ({"conditions": {"environments": ["homolog"]}}, "Input should be"),
    ({"template": tmpl(title_link="banco")}, "link do título que este evento não tem: banco"),
    ({"template": tmpl(buttons=[{"label": "Banco", "link": "banco"}])}, "link que este evento não tem"),
    ({"template": tmpl(buttons=[{"label": "X"}])}, "escolha um link do evento ou uma URL fixa"),
    ({"template": tmpl(buttons=[{"label": "X", "link": "fila", "url": "https://a/b"}])}, "escolha um link"),
    ({"template": tmpl(buttons=[{"label": "X", "url": "http://a/b"}])}, "precisa começar com https://"),
    ({"template": tmpl(buttons=[{"label": "X", "url": "ftp://a/b"}])}, "precisa começar com https://"),
    ({"template": tmpl(buttons=[{"label": "X", "link": "fila"}] * 6)}, "at most 5"),
    ({"template": tmpl(item="x")}, "linha de item só existe nos eventos em lista"),
    ({"template": tmpl(description="{{nao_existe}} {{requisicao.id}} {{versao}}")}, "{{nao_existe}}, {{versao}}"),
    ({"template": tmpl(footer={"text": "{{outra}}"})}, "{{outra}}"),
    ({"template": tmpl(details=[{"name": "{{x}}", "value": "v"}])}, "{{x}}"),
    ({"template": {"title": " ", "description": "", "content": ""}}, "a mensagem está vazia"),
    ({"template": tmpl(thumbnail="http://i/a.png")}, "URL https://"),
    ({"template": tmpl(image="ftp://i/a.png")}, "URL https://"),
    ({"template": tmpl(layout="html")}, "Input should be"),
    ({"template": tmpl(color=0x1000000)}, "less than or equal"),
    ({"template": tmpl(emoji={"unicode": "✅", "id": "123456"})}, "use um emoji"),
    ({"template": tmpl(emoji={})}, "use um emoji"),
    ({"template": tmpl(emoji={"id": "123456"})}, "String should match|precisa do name"),
    ({"name": ""}, "at least 1"),
])
def test_validacoes_da_regra(over, message):
    with pytest.raises(ValidationError, match=message):
        rule(**over)


def test_varios_erros_vem_juntos_para_a_tela_mostrar_de_uma_vez():
    with pytest.raises(ValidationError) as e:
        rule(channel_id=None, template=tmpl(item="x", title_link="banco"))
    msg = str(e.value)
    assert "escolha pelo menos um destino" in msg and "linha de item" in msg and "link do título" in msg


def test_variaveis_aceitas_pelo_evento_inclusive_cargos_e_pessoas():
    rule(template=tmpl(description="{{cargos}} {{pessoas}} {{quem_pediu}} {{quem_fez}} {{escopo}} {{requisicao.id}}"),
         role_ids=["800000000000000001"], mention_user_ids=[1])
    rule(event="deploy.failed", template=tmpl(title_link="banco", description="{{erro}} {{duracao}} {{banco}}",
                                              buttons=[{"label": "Matriz", "link": "matriz"}]),
         conditions={"environments": ["prod"], "kinds": ["rollback"], "skip_self": True, "scopes": ["vendas"]})


def test_imagem_pode_ser_uma_variavel_e_botao_com_url_https_passa():
    rule(template=tmpl(thumbnail="{{requisicao.id}}", image="https://i/a.png",
                       buttons=[{"label": "Docs", "url": "https://docs.exemplo/a"}]))


def test_lista_de_itens_do_lembrete_aceita_as_variaveis_do_item():
    base = {"event": "queue.dba_stale", "channel_id": "900000000000000001"}
    rule(**base, template=tmpl(item="{{requisicao.titulo}} {{horas_parada}}", description="{{quantidade_texto}} {{horas}}",
                              title_link="fila"))
    with pytest.raises(ValidationError, match=r"\{\{horas_parada\}\}"):   # variável de item fora da linha de item
        rule(**base, template=tmpl(description="{{horas_parada}}"))


def test_horas_do_lembrete_precisam_ser_positivas():
    base = {"event": "queue.dba_stale", "channel_id": "900000000000000001", "template": tmpl()}
    assert rule(**base, params={"stale_hours": 0.5}).params == {"stale_hours": 0.5}
    for bad in (0, -3):
        with pytest.raises(ValidationError, match="horas úteis do lembrete"):
            rule(**base, params={"stale_hours": bad})
    with pytest.raises(ValidationError):
        rule(**base, params={"stale_hours": "muitas"})


def test_catalogo_consistente():
    for ev in catalog.EVENTS:
        assert ev.key == ev.key.lower() and ev.key.count(".") == 1
        keys = [v.key for v in ev.vars]
        assert len(keys) == len(set(keys)), f"variável repetida em {ev.key}"
        assert set(ev.filters) <= set(catalog.FILTERS) and set(ev.links) <= set(catalog.LINKS)
    assert [e["key"] for e in catalog.as_json()["events"]] == [e.key for e in catalog.EVENTS]
