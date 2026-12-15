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


def test_muda_niveis_e_o_runner_le(client, gestor):  # noqa: F811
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
