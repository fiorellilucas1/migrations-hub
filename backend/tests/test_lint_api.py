"""Gestão → Linter: níveis das regras prontas, regras da casa, teste e histórico."""
import uuid

import pytest

from app import lint_rules
from tests.test_api import API, client, login  # noqa: F401 (fixture)
from tests.test_users import gestor, sql  # noqa: F401 (fixture)


@pytest.fixture(autouse=True)
def limpa(client):  # noqa: F811
    """Os níveis são do hub inteiro: volta tudo para a fábrica depois de cada teste."""
    yield
    sql(client, "DELETE FROM lint_levels")
    sql(client, "DELETE FROM lint_house_rules WHERE updated_by IS NOT NULL AND name LIKE 'T %%'")


def body(**over):
    return {"name": f"T {uuid.uuid4().hex[:8]}", "target": "trigger", "kind": "name", "pattern": "trg_{tabela}_.+",
            "message": "Use trg_.", "level": "warning", **over}


def changes(c, key):
    return [(r["old"], r["new"]) for r in sql(c, "SELECT old, new FROM lint_rule_changes WHERE rule_key = %s ORDER BY id", (key,))]


def test_so_gestor(client):  # noqa: F811
    login(client)
    assert client.get(f"{API}/lint/rules").status_code == 403
    assert client.patch(f"{API}/lint/rules", json={"changes": [{"key": "renaming-table", "level": "off"}]}).status_code == 403
    assert client.post(f"{API}/lint/house-rules", json=body()).status_code == 403
    assert client.post(f"{API}/lint/test", json={"rule": body(), "sql": "SELECT 1"}).status_code == 403


def test_lista_vem_de_fabrica_com_as_sugestoes_desligadas(client, gestor):  # noqa: F811
    r = gestor[0].get(f"{API}/lint/rules").json()
    assert {b["key"]: b["level"] for b in r["builtin"]} == lint_rules.DEFAULTS
    sugestoes = [h for h in r["house"] if h["updated_by_login"] is None]
    assert len(sugestoes) >= 15 and all(h["level"] == "off" for h in sugestoes)


def test_muda_niveis_e_o_checker_le(client, gestor):  # noqa: F811
    cli, _ = gestor
    rule = cli.post(f"{API}/lint/house-rules", json=body()).json()
    r = cli.patch(f"{API}/lint/rules", json={"changes": [{"key": "renaming-table", "level": "error"},
                                                         {"key": rule["key"], "level": "error"}]})
    assert r.status_code == 200, r.text
    b = next(b for b in r.json()["builtin"] if b["key"] == "renaming-table")
    assert (b["level"], b["default_level"]) == ("error", "warning") and b["updated_by_login"].startswith("gestor-")
    assert changes(client, "renaming-table")[-1] == ({"level": "warning"}, {"level": "error"})
    with client.app.state.pool.connection() as conn:
        cfg = lint_rules.load(conn)
    assert cfg.level("renaming-table") == "error"
    assert next(h for h in cfg.house if h["key"] == rule["key"])["level"] == "error"


def test_niveis_travados_e_tudo_ou_nada(client, gestor):  # noqa: F811
    cli, _ = gestor

    def patch(*pairs):
        return cli.patch(f"{API}/lint/rules", json={"changes": [{"key": k, "level": v} for k, v in pairs]}).status_code
    assert patch(("ban-drop-view", "off"), ("irreversible", "off")) == 400
    assert patch(("syntax-error", "warning")) == 400
    assert patch(("ban-drop-view", "off"), ("nao-existe", "off")) == 404
    assert patch(("ban-drop-view", "off"), ("ban-drop-view", "error")) == 400
    assert sql(client, "SELECT * FROM lint_levels") == []
    assert patch(("irreversible", "error")) == 200


def test_regra_da_casa_criar_mudar_apagar(client, gestor):  # noqa: F811
    cli, _ = gestor
    b = body()
    r = cli.post(f"{API}/lint/house-rules", json=b)
    assert r.status_code == 201 and r.json()["key"].startswith("casa-t-")
    key = r.json()["key"]
    assert cli.post(f"{API}/lint/house-rules", json={**b, "name": b["name"].upper()}).status_code == 409
    r = cli.put(f"{API}/lint/house-rules/{key}", json={**b, "pattern": "tg_.+"})
    assert r.status_code == 200 and r.json()["pattern"] == "tg_.+" and r.json()["key"] == key
    assert cli.delete(f"{API}/lint/house-rules/{key}").status_code == 204
    assert cli.delete(f"{API}/lint/house-rules/{key}").status_code == 404
    assert cli.put(f"{API}/lint/house-rules/{key}", json=b).status_code == 404
    criada, mudada, apagada = changes(client, key)
    assert criada[0] is None and criada[1]["pattern"] == b["pattern"]
    assert mudada == ({"pattern": b["pattern"]}, {"pattern": "tg_.+"})
    assert apagada[0]["pattern"] == "tg_.+" and apagada[1] is None


@pytest.mark.parametrize("over", [{"pattern": "("}, {"target": "table"}, {"kind": "require"}, {"target": "any", "pattern": "x"},
                                  {"name": "  "}, {"level": "fatal"}])
def test_recusa(client, gestor, over):  # noqa: F811
    assert gestor[0].post(f"{API}/lint/house-rules", json=body(**over)).status_code == 400


def test_testar(client, gestor):  # noqa: F811
    cli, _ = gestor

    def run(text, **over):
        return cli.post(f"{API}/lint/test", json={"rule": body(**over), "sql": text})
    trg = "CREATE TRIGGER {} BEFORE UPDATE ON iam.member EXECUTE FUNCTION f();"
    bad = run(trg.format("x"), level="off").json()
    assert bad["matched"] == 1 and bad["findings"][0]["level"] == "warning" and "trigger x" in bad["findings"][0]["message"]
    assert run(trg.format("trg_member_upd")).json() == {"matched": 1, "findings": []}
    assert run("SELECT 1").json() == {"matched": 0, "findings": []}
    slow = run(f"CREATE TABLE {'a' * 50}1 (id int)", target="table", pattern="(a+)+b")
    assert slow.status_code == 400 and "demorou" in slow.json()["detail"]


# --- POST /lint/review: os padrões na tela de requisição ----------------------------------------------------------

@pytest.fixture()
def regras(client, gestor):  # noqa: F811
    cli, _ = gestor
    return {k: cli.post(f"{API}/lint/house-rules", json=body(**v)).json()["key"] for k, v in {
        "index": {"target": "index", "pattern": "ix_{tabela}_.+"},
        "column": {"target": "column", "pattern": "[a-z_]+", "level": "error"},
        "any": {"target": "any", "kind": "forbid", "pattern": "TO PUBLIC"},
        "off": {"target": "table", "pattern": "x", "level": "off"}}.items()}


def test_review_do_sql_para_quem_pede(client, regras):  # noqa: F811
    cli = login(client)   # dev-ana: não é gestora
    r = cli.post(f"{API}/lint/review", json={"sql": "CREATE TABLE iam.a (id1 int);\nCREATE INDEX x ON iam.a (id1);"})
    assert r.status_code == 200, r.text
    out = r.json()
    mine = {x["key"]: x["checked"] for x in out["rules"] if x["key"] in regras.values()}
    assert mine == {regras["index"]: 1, regras["column"]: 1, regras["any"]: 2}   # desligada não aparece
    assert {(f["rule"], f["level"], f["index"]) for f in out["findings"]} == {
        (regras["column"], "error", 0), (regras["index"], "warning", 1)}
    assert out["error"] is None


def test_review_do_guiado_por_operacao(client, regras):  # noqa: F811
    cli = login(client)
    ops = [{"type": "create_table", "table": "iam.pedido", "columns": [{"name": "id", "data_type": "bigint"}]},
           {"type": "create_index", "table": "iam.pedido", "columns": ["id"], "name": "idx"},
           {"type": "rename_column", "table": "iam.pedido", "column": "id", "new_name": "id2"},
           {"type": "set_not_null", "table": "iam.pedido", "column": "id9"}]
    out = cli.post(f"{API}/lint/review", json={"operations": ops}).json()
    assert {(f["rule"], f["index"]) for f in out["findings"]} == {(regras["index"], 1), (regras["column"], 2)}
    assert next(x for x in out["rules"] if x["key"] == regras["any"])["checked"] == 0
    assert cli.post(f"{API}/lint/review", json={"operations": []}).json()["findings"] == []
    assert cli.post(f"{API}/lint/review", json={}).status_code == 400
    assert cli.post(f"{API}/lint/review", json={"operations": [], "sql": "x"}).status_code == 400


def test_review_com_regra_lenta_diz_qual(client, gestor):  # noqa: F811
    rule = gestor[0].post(f"{API}/lint/house-rules", json=body(target="table", pattern="(a+)+b")).json()
    out = login(client).post(f"{API}/lint/review", json={"sql": f"CREATE TABLE {'a' * 50}1 (id int)"}).json()
    assert out["findings"] == [] and rule["name"] in out["error"]


# --- regras montadas na tela --------------------------------------------------------------------------------------

@pytest.fixture()
def montada(client, gestor):  # noqa: F811
    cli, made = gestor[0], []

    def post(target, kind, params, **over):
        r = cli.post(f"{API}/lint/house-rules", json={"target": target, "kind": kind, "params": params, "level": "error", **over})
        if r.status_code == 201:
            made.append(r.json()["key"])
        return r
    yield post
    for key in made:
        cli.delete(f"{API}/lint/house-rules/{key}")


def test_regra_montada_ganha_a_frase_como_nome(client, gestor, montada):  # noqa: F811
    cli, params = gestor[0], {"columns": ["zz_um", "zz_dois"]}
    r = montada("table", "columns", params)
    assert r.status_code == 201, r.text
    out = r.json()
    assert (out["name"], out["params"], out["pattern"]) == ("Toda tabela precisa ter as colunas zz_um e zz_dois", params, "")
    assert montada("table", "columns", params).status_code == 409
    assert montada("table", "columns", {"columns": []}).status_code == 400
    assert montada("constraint", "name", None, name="x", pattern="x").status_code == 400
    assert cli.post(f"{API}/lint/house-rules", json={"target": "table", "kind": "name", "pattern": "x", "level": "off"}).status_code == 400
    r = cli.put(f"{API}/lint/house-rules/{out['key']}", json={"target": "table", "kind": "columns", "params": {"columns": ["zz_um"]},
                                                              "level": "warning"})
    assert r.status_code == 200 and r.json()["name"] == "Toda tabela precisa ter a coluna zz_um"
    assert changes(client, out["key"])[-1][1]["params"] == {"columns": ["zz_um"]}


def test_exemplo(client, gestor):  # noqa: F811
    cli = gestor[0]
    r = cli.post(f"{API}/lint/example", json={"target": "table", "kind": "has_pk", "params": {}}).json()
    assert r["name"] == "Toda tabela precisa ter chave primária" and "PRIMARY KEY" in r["ok"] and "PRIMARY KEY" not in r["bad"]
    assert cli.post(f"{API}/lint/example", json={"target": "any", "kind": "has_pk", "params": {}}).status_code == 400
    assert login(client).post(f"{API}/lint/example", json={"target": "table", "kind": "has_pk", "params": {}}).status_code == 403


def test_review_do_guiado_com_regra_montada(client, montada):  # noqa: F811
    keys = {k: montada(*v).json()["key"] for k, v in {
        "cols": ("table", "columns", {"columns": ["zz_at"]}), "pk": ("table", "has_pk", {}),
        "tipo": ("column", "type_by_name", {"suffix": "zz_at", "type": "timestamptz"}),
        "ix": ("index", "format", {"prefixes": ["zz"], "with_table": True}),
        "bloco": ("any", "no_blocks", {"items": ["zz proibido"]})}.items()}
    ops = [{"type": "create_table", "table": "iam.pedido", "columns": [{"name": "id", "data_type": "bigint", "primary_key": True}]},
           {"type": "create_index", "table": "iam.pedido", "columns": ["id"], "name": "idx"}]
    cli = login(client)
    out = cli.post(f"{API}/lint/review", json={"operations": ops}).json()
    assert {(f["rule"], f["index"]) for f in out["findings"]} == {(keys["cols"], 0), (keys["ix"], 1)}
    shown = {r["key"]: r for r in out["rules"]}
    assert (shown[keys["ix"]]["kind"], shown[keys["ix"]]["pattern"]) == ("name", "zz_{tabela}_[a-z0-9_]+")
    assert shown[keys["ix"]]["hint"] == "Comece com zz_tabela_, em minúsculas"
    assert shown[keys["bloco"]]["later"] is True and shown[keys["pk"]]["later"] is False
    ops.append({"type": "add_column", "table": "iam.pedido", "column": {"name": "zz_at", "data_type": "date"}})
    out = cli.post(f"{API}/lint/review", json={"operations": ops}).json()
    assert {(f["rule"], f["index"]) for f in out["findings"]} == {(keys["ix"], 1), (keys["tipo"], 2)}


def test_sugestoes_de_fabrica_viraram_regras_montadas(client, gestor):  # noqa: F811
    house = {h["key"]: h for h in gestor[0].get(f"{API}/lint/rules").json()["house"]}
    ix = house["casa-indice-prefixo"]
    assert (ix["kind"], ix["params"], ix["pattern"]) == ("format", {"prefixes": ["ix", "uq"], "with_table": True}, "")
    assert all(h["params"] is not None for h in house.values() if h["updated_by_login"] is None)
