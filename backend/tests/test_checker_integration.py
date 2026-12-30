"""Checker de ponta a ponta, com Liquibase e o Postgres dos checks de verdade.

Só roda dentro do container do checker (precisa do binário `liquibase`, do pg_dump e do check-db):
    docker compose run --rm hub-checker pytest tests/test_checker_integration.py
"""
import os
import shutil
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.db import CONN_OPTIONS
from app.git.local import LocalGitProvider
from app.generation import fact_keys
from app.checker.run import CheckerConfig, refresh_scope_schema, run_check_one
from app import releases
from app.schema_state import facts_for
from app.publisher import publish_one

pytestmark = pytest.mark.skipif(shutil.which("liquibase") is None or not os.environ.get("HUB_CHECK_DB_PASSWORD"),
                                reason="só no container do checker")


@pytest.fixture()
def hub():
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                         options=CONN_OPTIONS) as c:
        yield c


@pytest.fixture()
def provider(tmp_path):
    return LocalGitProvider(tmp_path / "changelogs.git")


@pytest.fixture()
def cfg():
    return CheckerConfig.from_env()


def checked(hub, provider, cfg, *, mode, inp, scope="clientea", title="Migration de teste", jira=None):
    """Cria a requisição, publica no Git (publisher) e roda o check. Devolve (requisição, check_run, decisões)."""
    dev = hub.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    facts, version = {}, None
    if mode == "guided" and fact_keys(inp["operations"]):  # como a API: lê o estado do escopo e guarda
        while refresh_scope_schema(cfg, hub, provider):
            pass
        facts, version = facts_for(hub, scope, mode, inp)
    rid = hub.execute("""INSERT INTO requests (requester_id, title, mode, scope, input, schema_facts, schema_version)
                         VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                      (dev, title, mode, scope, Jsonb(inp), Jsonb(facts) if version is not None else None,
                       version)).fetchone()["id"]
    if jira:
        hub.execute("UPDATE requests SET jira_issue_key = %s, jira_issue_summary = 'demanda' WHERE id = %s", (jira, rid))
    assert publish_one(hub, provider, only_request_id=rid)
    crs = [r["id"] for r in hub.execute("""SELECT cr.id FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
                                           WHERE m.request_id = %s ORDER BY cr.id""", (rid,)).fetchall()]
    for cr in crs:   # a rodada: um check por banco do escopo; devolve o último
        assert run_check_one(hub, provider, cfg, only_check_run_id=cr)
    req = hub.execute("SELECT * FROM requests WHERE id = %s", (rid,)).fetchone()
    run = hub.execute("SELECT * FROM check_runs WHERE id = %s", (cr,)).fetchone()
    decisions = hub.execute("SELECT * FROM decisions WHERE check_run_id = %s", (cr,)).fetchall()
    return req, run, decisions


def steps(run):
    return {s["name"]: s["status"] for s in run["result"]["steps"]}


def add_column(table="iam.member", name="email", data_type="varchar(255)", **extra):
    return {"operations": [{"type": "add_column", "table": table, "column": {"name": name, "data_type": data_type, **extra}}]}


def test_migration_boa_vai_para_o_dba(hub, provider, cfg):
    req, run, decisions = checked(hub, provider, cfg, mode="guided", inp=add_column())
    assert run["status"] == "succeeded", run["result"]
    assert steps(run) == {"preparar": "passed", "dry-run": "passed", "lint": "passed", "aplicar": "passed",
                          "desfazer": "passed", "reaplicar": "passed"}
    assert "ALTER TABLE iam.member ADD email VARCHAR(255)" in run["result"]["generated_sql"]
    assert run["result"]["rollback_sql"] == "ALTER TABLE iam.member DROP COLUMN email;"   # base da reversão
    assert "+    email character varying(255)" in run["result"]["schema_diff"]
    assert req["status"] == "awaiting_dba"
    assert decisions == []
    # o banco de teste foi apagado
    with cfg.admin_conn() as admin:
        assert admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (f"run_{run['id']}",)).fetchone() is None


def test_grava_o_andamento_enquanto_roda_e_limpa_no_fim(hub, provider, cfg, monkeypatch):
    from app.checker import run as rr
    seen, real = [], rr._save_progress

    def spy(conn, check_run_id, steps):
        real(conn, check_run_id, steps)
        seen.append([s["name"] for s in conn.execute("SELECT progress FROM check_runs WHERE id = %s",
                                                     (check_run_id,)).fetchone()["progress"]])
    monkeypatch.setattr(rr, "_save_progress", spy)
    _, run, _ = checked(hub, provider, cfg, mode="guided", inp=add_column(name="andamento"))
    assert seen[0] == ["preparar"] and seen[-1] == ["preparar", "dry-run", "lint", "aplicar", "desfazer", "reaplicar"]
    assert run["progress"] is None and run["status"] == "succeeded"


def test_o_andamento_do_lint_ja_traz_os_achados(hub, provider, cfg, monkeypatch):
    from app.checker import run as rr
    seen, real = [], rr._save_progress

    def spy(conn, check_run_id, steps):
        real(conn, check_run_id, steps)
        seen.append(conn.execute("SELECT progress FROM check_runs WHERE id = %s", (check_run_id,)).fetchone()["progress"])
    monkeypatch.setattr(rr, "_save_progress", spy)
    _, run, _ = checked(hub, provider, cfg, mode="guided", inp=add_column(name="achados", nullable=False))
    lint = next(s for s in seen[-1] if s["name"] == "lint")
    assert lint["findings"] == len(run["result"]["lint"]) > 0
    assert all("findings" not in s for s in seen[-1] if s["name"] != "lint")


def test_not_null_sem_default_e_reprovado_pelo_lint(hub, provider, cfg):
    req, run, decisions = checked(hub, provider, cfg, mode="guided", inp=add_column(nullable=False))
    assert run["status"] == "failed"
    s = steps(run)
    assert s["lint"] == "failed"
    assert s["aplicar"] == "passed"            # no banco vazio aplicaria; quem pega é o lint
    assert req["status"] == "rejected"
    [d] = decisions
    assert (d["decision"], d["origin"]) == ("rejected", "automatic")
    assert "`not null` and has no default" in d["reason"]   # mensagem do Squawk (adding-required-field)
    assert [f["rule"] for f in run["result"]["lint"]] == ["adding-required-field"]
    assert "### lint: squawk --reporter json" in run["log"] and "[error] adding-required-field:" in run["log"]


def test_regra_da_casa_em_erro_reprova(hub, provider, cfg):
    hub.execute("""INSERT INTO lint_house_rules (key, name, target, kind, pattern, message, level)
                   VALUES ('casa-teste-checker', 'Coluna de teste', 'column', 'name', 'zz_.+', 'Use zz_.', 'error')""")
    try:
        req, run, [d] = checked(hub, provider, cfg, mode="guided", inp=add_column())
    finally:
        hub.execute("DELETE FROM lint_house_rules WHERE key = 'casa-teste-checker'")
    assert steps(run)["lint"] == "failed" and req["status"] == "rejected"
    assert "Coluna de teste (coluna email): Use zz_." in d["reason"]
    assert "[error] casa-teste-checker:" in run["log"]


def test_padrao_lento_e_erro_do_hub_e_nao_reprova(hub, provider, cfg):
    hub.execute("""INSERT INTO lint_house_rules (key, name, target, kind, pattern, level)
                   VALUES ('casa-teste-lenta', 'Regra lenta', 'column', 'name', '(a+)+b', 'error')""")
    try:
        req, run, decisions = checked(hub, provider, cfg, mode="guided", inp=add_column(name="a" * 50 + "1"))
    finally:
        hub.execute("DELETE FROM lint_house_rules WHERE key = 'casa-teste-lenta'")
    assert run["status"] == "error" and decisions == [] and req["status"] != "rejected"
    assert "Regra lenta" in run["log"]


def test_sql_invalido_falha_no_aplicar_e_pula_o_resto(hub, provider, cfg):
    req, run, decisions = checked(hub, provider, cfg, mode="sql",
                                  inp={"sql": "ALTER TABLE iam.nao_existe ADD x int;",
                                       "rollback_sql": "ALTER TABLE iam.nao_existe DROP COLUMN x;"})
    s = steps(run)
    assert (s["aplicar"], s["desfazer"], s["reaplicar"]) == ("failed", "skipped", "skipped")
    assert run["status"] == "failed" and req["status"] == "rejected" and len(decisions) == 1


def test_rollback_que_nao_desfaz_e_reprovado(hub, provider, cfg):
    req, run, _ = checked(hub, provider, cfg, mode="sql",
                          inp={"sql": "CREATE TABLE iam.extra (id int);", "rollback_sql": "SELECT 1;"})
    s = steps(run)
    assert (s["aplicar"], s["desfazer"], s["reaplicar"]) == ("passed", "failed", "skipped")
    detail = next(x["detail"] for x in run["result"]["steps"] if x["name"] == "desfazer")
    assert "não voltou o schema" in detail and "iam.extra" in detail
    assert "\n" not in detail                                    # só o resumo; o diff vai para o log
    assert "### desfazer (diff)" in run["log"] and "CREATE TABLE iam.extra" in run["log"]
    assert req["status"] == "rejected"


def test_drop_column_passa_com_aviso(hub, provider, cfg):
    # member_id é a coluna do meio: o rollback a recria no fim, e isso não pode reprovar
    req, run, _ = checked(hub, provider, cfg, mode="sql", inp={
        "sql": "ALTER TABLE iam.member_login DROP COLUMN member_id;",
        "rollback_sql": "ALTER TABLE iam.member_login ADD COLUMN member_id bigint NOT NULL "
                        "REFERENCES iam.member (id);"})
    assert run["status"] == "succeeded", run["result"]
    assert [w["rule"] for w in run["result"]["warnings"]] == ["irreversible"]   # sem o ban-drop-column repetido
    assert req["status"] == "awaiting_dba"


def test_concurrently_funciona(hub, provider, cfg):
    _, run, _ = checked(hub, provider, cfg, mode="sql", inp={
        "sql": "CREATE INDEX CONCURRENTLY ix_member_name ON iam.member (name);",
        "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_name;"})
    assert run["status"] == "succeeded", run["result"]


def test_escopo_de_cliente(hub, provider, cfg):
    _, run, _ = checked(hub, provider, cfg, mode="guided", scope="clientea",
                        inp=add_column(name="apelido", data_type="text"))
    assert run["status"] == "succeeded", run["result"]
    assert "--label-filter=whitelabel or clientea" in run["log"]


def test_baseline_ausente_e_error_sem_decisao(hub, provider, cfg):
    bad = replace(cfg, baseline_path=Path("/nao/existe.dump"))
    req, run, decisions = checked(hub, provider, bad, mode="guided", inp=add_column(name="z", data_type="text"))
    assert run["status"] == "error"
    assert "baseline não encontrada" in run["result"]["error"]
    assert decisions == []
    assert req["status"] == "awaiting_checks"    # ninguém é reprovado por problema do hub; volta a esperar check


def test_commit_antigo_nao_muda_a_requisicao(hub, provider, cfg):
    req, run, _ = checked(hub, provider, cfg, mode="guided", inp=add_column(name="w", data_type="text"))
    assert req["status"] == "awaiting_dba"
    # chega um commit mais novo (correção) e o check do commit antigo roda de novo
    hub.execute("""INSERT INTO migrations (request_id, changeset_id, file_path, scope, commit_sha)
                   VALUES (%s, 'cs', 'f.yaml', 'whitelabel', %s)""", (req["id"], "f" * 40))
    old = hub.execute("INSERT INTO check_runs (migration_id) VALUES (%s) RETURNING id", (run["migration_id"],)).fetchone()["id"]
    hub.execute("UPDATE requests SET status = 'checking' WHERE id = %s", (req["id"],))
    assert run_check_one(hub, provider, cfg, only_check_run_id=old)
    assert hub.execute("SELECT status FROM requests WHERE id = %s", (req["id"],)).fetchone()["status"] == "checking"


def test_fila_vazia(hub, provider, cfg):
    assert run_check_one(hub, provider, cfg, only_check_run_id=-1) is False


def test_changelog_yaml_da_main_roda_no_liquibase_sem_o_hub(hub, provider, cfg, tmp_path):
    """O changelog.yaml que o merge grava na main aplica as versões na ordem, com o filtro de label, só com o
    Liquibase (o caminho de emergência sem o hub)."""
    import subprocess

    from psycopg import sql as q

    from app.checker.liquibase import Liquibase
    from app.checker.run import _baseline_template, choose_baseline
    from app.versions import CHANGELOG_PATH, changelog_yaml

    whitelabel, _, _ = checked(hub, provider, cfg, mode="sql", title="Tabela whitelabel", scope="whitelabel",
                         inp={"sql": "CREATE TABLE iam.cl_core (id int);", "rollback_sql": "DROP TABLE iam.cl_core;"})
    cli, _, _ = checked(hub, provider, cfg, mode="sql", scope="clientea", title="Tabela do cliente",
                        inp={"sql": "CREATE TABLE iam.cl_cliente (id int);",
                             "rollback_sql": "DROP TABLE iam.cl_cliente;"})
    files = {r["request_id"]: r["file_path"] for r in hub.execute(
        "SELECT request_id, file_path FROM migrations WHERE request_id IN (%s, %s)", (whitelabel["id"], cli["id"])).fetchall()}
    # Merges só no Git (sem gravar versão no banco, para não mexer na "main" dos outros testes).
    versions = [(1, whitelabel["id"], files[whitelabel["id"]]), (2, cli["id"], files[cli["id"]])]
    for n, rid, _ in versions:
        branch = hub.execute("SELECT branch FROM requests WHERE id = %s", (rid,)).fetchone()["branch"]
        provider.merge(branch=branch, message=f"merge: versão {n}", changelog_path=CHANGELOG_PATH,
                       changelog_content=changelog_yaml([v for v in versions if v[0] <= n]))
    main = tmp_path / "main"
    subprocess.run(["git", "clone", "--quiet", "--branch", "main", str(provider.repo), str(main)], check=True)

    lb = Liquibase(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user, password=cfg.check_password)
    template = _baseline_template(cfg, provider, choose_baseline(cfg, None, "whitelabel"))
    results = {}
    for name, labels in (("lbmain_clientea", "whitelabel or clientea"), ("lbmain_outro", "whitelabel or outro")):
        with cfg.admin_conn() as admin:
            admin.execute(q.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(q.Identifier(name)))
            admin.execute(q.SQL("CREATE DATABASE {} TEMPLATE {}").format(q.Identifier(name), q.Identifier(template)))
        try:
            r = lb.run(name, main, CHANGELOG_PATH, ["update"], label_filter=labels)
            assert r.ok, r.output
            with psycopg.connect(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user,
                                 password=cfg.check_password, dbname=name) as c:
                results[name] = {t for (t,) in c.execute(
                    "SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'cl_%'").fetchall()}
        finally:
            with cfg.admin_conn() as admin:
                admin.execute(q.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(q.Identifier(name)))
    assert results == {"lbmain_clientea": {"cl_core", "cl_cliente"}, "lbmain_outro": {"cl_core"}}


def test_status_checking_so_enquanto_o_checker_roda(hub, provider, cfg, monkeypatch):
    """awaiting_checks (na fila) → checking (o checker pegou) → resultado. Com erro do hub, volta a awaiting_checks."""
    import app.checker.run as rr
    req, run, _ = checked(hub, provider, cfg, mode="guided", inp=add_column(name="st", data_type="text"))
    cr = hub.execute("INSERT INTO check_runs (migration_id) VALUES (%s) RETURNING id", (run["migration_id"],)).fetchone()["id"]
    hub.execute("UPDATE requests SET status = 'awaiting_checks' WHERE id = %s", (req["id"],))
    seen = {}

    def fake_execute(cfg_, hub_, provider_, job, progress=None):
        seen["status"] = hub.execute("SELECT status FROM requests WHERE id = %s", (req["id"],)).fetchone()["status"]
        return rr.Outcome(error="InfraError: simulado")

    monkeypatch.setattr(rr, "execute", fake_execute)
    assert run_check_one(hub, provider, cfg, only_check_run_id=cr)
    assert seen["status"] == "checking"
    assert hub.execute("SELECT status FROM requests WHERE id = %s", (req["id"],)).fetchone()["status"] == "awaiting_checks"


# --- baseline por escopo -----------------------------------------------------

@pytest.fixture()
def baselines(tmp_path, cfg):
    """Pasta com x.sql: a baseline padrão mais iam.only_x (o cliente x tem uma tabela que os outros não têm)."""
    d = tmp_path / "baselines"
    d.mkdir()
    (d / "x.sql").write_text(cfg.baseline_path.read_text() + "\nCREATE TABLE iam.only_x (id int PRIMARY KEY);\n")
    (d / "README.md").write_text("não é baseline")
    return replace(cfg, baselines_dir=d)


ONLY_X = {"sql": "ALTER TABLE iam.only_x ADD COLUMN y int;", "rollback_sql": "ALTER TABLE iam.only_x DROP COLUMN y;"}


@pytest.fixture()
def banco_x(hub):
    """Um banco do cliente x (ativo), ao lado do clientea do seed."""
    tid = hub.execute("INSERT INTO target_databases (client, environment, connection_ref) VALUES ('x', 'dev', "
                      "'secret/x-dev') RETURNING id").fetchone()["id"]
    yield tid
    hub.execute("DELETE FROM scope_schema WHERE scope = 'x'")
    hub.execute("DELETE FROM target_databases WHERE id = %s", (tid,))


def test_migration_do_banco_usa_a_baseline_dele(hub, provider, baselines):
    req, run, _ = checked(hub, provider, baselines, mode="sql", inp=ONLY_X, scope="x")
    assert run["status"] == "succeeded", run["result"]
    assert run["result"]["baseline"] == "x.sql"
    assert run["scope"] == "x"
    assert "### baseline: x.sql" in run["log"]
    assert "--label-filter=whitelabel or x" in run["log"]
    assert req["status"] == "awaiting_dba"


def test_banco_sem_baseline_propria_usa_a_padrao(hub, provider, baselines):
    from app.checker.run import DEFAULT_BASELINE
    _, run, _ = checked(hub, provider, baselines, mode="sql", inp=ONLY_X, scope="y")
    assert run["result"]["baseline"] == DEFAULT_BASELINE
    assert run["status"] == "failed"                      # iam.only_x só existe na v0 do x


def test_sem_pasta_de_baselines_usa_a_baseline_unica(hub, provider, cfg, tmp_path):
    from app.checker.run import DEFAULT_BASELINE, choose_baseline
    src = choose_baseline(replace(cfg, baselines_dir=None), hub, "x")
    assert (src.path, src.name, src.commit) == (cfg.baseline_path, DEFAULT_BASELINE, None)
    empty = tmp_path / "vazia"
    empty.mkdir()
    assert choose_baseline(replace(cfg, baselines_dir=empty), hub, "whitelabel").name == DEFAULT_BASELINE
    _, run, _ = checked(hub, provider, replace(cfg, baselines_dir=empty), mode="guided", inp=add_column(name="bl_padrao"))
    assert run["status"] == "succeeded" and run["result"]["baseline"] == DEFAULT_BASELINE


# name: sem default anterior, todas no rollback automático do Liquibase.
# created_at: tem default (now()), o changeset ganha o rollback explícito com o inverso de todas.
@pytest.mark.parametrize("default_column", ["name", "created_at"])
def test_operacoes_com_rollback_automatico_aplicam_desfazem_e_reaplicam(hub, provider, cfg, default_column):
    ops = {"operations": [
        {"type": "create_table", "table": "iam.address", "columns": [
            {"name": "id", "data_type": "bigint", "primary_key": True}, {"name": "member_id", "data_type": "bigint"},
            {"name": "zip", "data_type": "text"}]},
        {"type": "create_index", "table": "iam.address", "columns": ["member_id"], "name": "ix_address_member_id"},
        {"type": "add_foreign_key", "table": "iam.address", "columns": ["member_id"], "references_table": "iam.member",
         "references_columns": ["id"], "name": "fk_address_member"},
        {"type": "add_unique", "table": "iam.address", "columns": ["zip"], "name": "uq_address_zip"},
        {"type": "set_not_null", "table": "iam.address", "column": "zip"},
        {"type": "drop_not_null", "table": "iam.member", "column": "name"},
        {"type": "set_default", "table": "iam.member", "column": default_column, "default": "'2020-01-01'"},
        {"type": "rename_column", "table": "iam.member_login", "column": "logged_at", "new_name": "logado_em"},
        {"type": "create_table", "table": "iam.tag", "columns": [{"name": "id", "data_type": "bigint", "nullable": False}]},
        {"type": "add_primary_key", "table": "iam.tag", "columns": ["id"], "name": "pk_tag"},
        {"type": "rename_table", "table": "iam.tag", "new_name": "etiqueta"},
        {"type": "create_sequence", "sequence": "iam.code_seq", "start": 1000},
        {"type": "rename_sequence", "sequence": "iam.code_seq", "new_name": "codigo_seq"},
    ]}
    req, run, _ = checked(hub, provider, cfg, mode="guided", inp=ops, title="Todas as operações")
    assert run["status"] == "succeeded", run["result"]
    assert steps(run) == {"preparar": "passed", "dry-run": "passed", "lint": "passed", "aplicar": "passed",
                          "desfazer": "passed", "reaplicar": "passed"}
    sql_out = run["result"]["generated_sql"]
    assert "NOT VALID" in sql_out and "RENAME COLUMN logged_at TO logado_em" in sql_out
    assert req["status"] == "awaiting_dba"


def test_pk_em_coluna_que_aceita_nulo_desfaz(hub, provider, cfg):
    # Req. 42: a PK torna a coluna NOT NULL; o desfazer precisa devolver o nulo, senão o diff reprova.
    ops = {"operations": [
        {"type": "create_table", "table": "iam.pk_nula", "columns": [{"name": "codigo", "data_type": "text"}]},
        {"type": "add_primary_key", "table": "iam.pk_nula", "columns": ["codigo"], "name": "pk_pk_nula"}]}
    req, run, _ = checked(hub, provider, cfg, mode="guided", inp=ops, title="PK em coluna nula")
    assert run["status"] == "succeeded", run["result"]
    assert steps(run)["desfazer"] == "passed" and steps(run)["reaplicar"] == "passed"
    assert "drop not null" in run["result"]["rollback_sql"].lower()


def test_rollback_com_funcao_dollar_quote_desfaz(hub, provider, cfg):
    # Como na reversão de uma versão que criou uma função: o corpo entre $$ (com ";" dentro) fica no rollback.
    # No SQL formatado do Liquibase, as linhas --rollback eram cortadas em ";" e o desfazer falhava.
    fn = ("CREATE FUNCTION iam.fx_noop() RETURNS void LANGUAGE plpgsql AS $$\n"
          "DECLARE x int;\nBEGIN x := 1; END\n$$;")
    req, run, _ = checked(hub, provider, cfg, mode="sql", inp={
        "sql": "CREATE TABLE iam.fx (id int);",
        "rollback_sql": f"DROP TABLE iam.fx;\n{fn}\nDROP FUNCTION iam.fx_noop();"})
    assert run["status"] == "succeeded", run["result"]
    assert steps(run)["desfazer"] == "passed"
    assert "Unterminated dollar quote" not in (run["log"] or "")


# --- baseline no repositório de changelogs e modelo da main --------------------

@pytest.fixture()
def git_baselines(hub):
    yield
    hub.execute("DELETE FROM baselines")


def test_baseline_registrada_no_git_vale_para_o_escopo(hub, provider, cfg, git_baselines):
    from app import baselines
    whitelabel = cfg.baseline_path.read_text()
    row = baselines.register(hub, provider, scope="x",
                             content=whitelabel + "\nCREATE TABLE iam.only_x (id int PRIMARY KEY);\n")
    assert row["file_path"] == "baselines/x.sql" and row["created_by"] is None
    assert "iam.only_x" in provider.read_file("main", "baselines/x.sql")
    # a v0 é fixa: registrar de novo é recusado
    with pytest.raises(baselines.BaselineFixed):
        baselines.register(hub, provider, scope="x", content=whitelabel)

    req, run, _ = checked(hub, provider, cfg, mode="sql", inp=ONLY_X, scope="x")
    assert run["status"] == "succeeded", run["result"]
    assert run["result"]["baseline"] == f"baselines/x.sql@{row['commit_sha'][:12]}"
    # whitelabel sem baseline registrada: cai na de arquivo, que não tem iam.only_x
    _, run, _ = checked(hub, provider, cfg, mode="sql", inp=ONLY_X, scope="whitelabel")
    assert run["status"] == "failed" and not run["result"]["baseline"].startswith("baselines/")


def test_baseline_no_formato_custom_e_recusada(hub, provider):
    from app import baselines
    with pytest.raises(baselines.BaselineError, match="formato custom"):
        baselines.register(hub, provider, scope="x", content="PGDMP\x01...")
    with pytest.raises(baselines.BaselineError, match="inválido"):
        baselines.register(hub, provider, scope="x:dev", content="SELECT 1;")      # o ambiente não é escopo
    with pytest.raises(baselines.BaselineError, match="inválido"):
        baselines.register(hub, provider, scope="Cliente X", content="SELECT 1;")


def test_modelo_da_main_e_reaproveitado_e_refeito_quando_entra_versao(hub, provider, cfg):
    def model(run):
        return next(l for l in run["log"].splitlines() if l.startswith("### modelo:")).split()[2]

    def exists(name):
        with cfg.admin_conn() as admin:
            return admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None

    req, run1, _ = checked(hub, provider, cfg, mode="sql", title="Vira versão",
                           inp={"sql": "CREATE TABLE iam.mdl (id int);", "rollback_sql": "DROP TABLE iam.mdl;"})
    _, run2, _ = checked(hub, provider, cfg, mode="guided", inp=add_column(name="mdl_a", data_type="text"))
    first = model(run1)
    assert first == model(run2) and exists(first)           # o segundo check copiou o mesmo modelo
    # entra uma versão na main: o próximo check monta o modelo novo (com a tabela) e apaga o antigo
    mig = hub.execute("SELECT id, commit_sha FROM migrations WHERE request_id = %s", (req["id"],)).fetchone()
    hub.execute("""UPDATE migrations SET version_number = nextval('migration_version_seq'), merged_at = now(),
                   merge_commit_sha = commit_sha WHERE id = %s""", (mig["id"],))
    try:
        _, run3, _ = checked(hub, provider, cfg, mode="sql", inp={"sql": "ALTER TABLE iam.mdl ADD COLUMN b int;",
                                                                 "rollback_sql": "ALTER TABLE iam.mdl DROP COLUMN b;"})
        assert run3["status"] == "succeeded", run3["result"]
        assert model(run3) != first and exists(model(run3)) and not exists(first)
    finally:
        hub.execute("UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL "
                    "WHERE id = %s", (mig["id"],))


def test_aprovar_vira_versao_e_o_proximo_check_parte_dela(hub, provider, cfg):
    # A cria a coluna; B indexa a coluna e só passa depois que A vira versão. A base do check é a main do escopo.
    dba = hub.execute("SELECT id FROM users WHERE github_id = 1002").fetchone()["id"]
    index = {"sql": "CREATE INDEX ix_member_rel_tel ON iam.member (rel_tel);",
             "rollback_sql": "DROP INDEX iam.ix_member_rel_tel;"}
    try:
        req, run, _ = checked(hub, provider, cfg, mode="sql", inp={"sql": "ALTER TABLE iam.member ADD COLUMN rel_tel text;",
                                                                  "rollback_sql": "ALTER TABLE iam.member DROP COLUMN rel_tel;"})
        assert run["status"] == "succeeded", run["result"]
        assert run["result"]["base"] == releases.check_base(hub, req["scope"])
        _, before, _ = checked(hub, provider, cfg, mode="sql", inp=index)
        assert before["status"] == "failed" and steps(before)["aplicar"] == "failed"
        mig = hub.execute("SELECT id, file_path FROM migrations WHERE request_id = %s", (req["id"],)).fetchone()
        with hub.transaction():
            releases.lock(hub)
            rel = releases.enter(hub, provider, req, mig, dba)
        assert releases.label(rel) == f"{req['scope']} {rel['number']}"
        _, after, _ = checked(hub, provider, cfg, mode="sql", inp=index)
        assert after["status"] == "succeeded", after["result"]
    finally:
        hub.execute("UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL, release_id = NULL "
                    "WHERE release_id IS NOT NULL")
        hub.execute("DELETE FROM releases")


def test_novo_teste_que_reprova_tira_da_fila_do_dba(hub, provider, cfg):
    req, run, _ = checked(hub, provider, cfg, mode="sql", inp={"sql": "ALTER TABLE iam.member ADD COLUMN rc text;",
                                                              "rollback_sql": "ALTER TABLE iam.member DROP COLUMN rc;"})
    assert req["status"] == "awaiting_dba"
    other, _, _ = checked(hub, provider, cfg, mode="sql", inp={"sql": "ALTER TABLE iam.member ADD COLUMN rc text;",
                                                              "rollback_sql": "ALTER TABLE iam.member DROP COLUMN rc;"})
    mig = hub.execute("SELECT id FROM migrations WHERE request_id = %s", (other["id"],)).fetchone()["id"]
    hub.execute("""UPDATE migrations SET version_number = nextval('migration_version_seq'), merged_at = now(),
                   merge_commit_sha = commit_sha WHERE id = %s""", (mig,))
    try:
        releases.recheck(hub, scope="clientea")
        cr = hub.execute("SELECT id FROM check_runs WHERE migration_id = %s AND status = 'queued'",
                         (run["migration_id"],)).fetchone()["id"]
        status = lambda: hub.execute("SELECT status FROM requests WHERE id = %s", (req["id"],)).fetchone()["status"]
        assert status() == "awaiting_dba"
        assert run_check_one(hub, provider, cfg, only_check_run_id=cr)
        assert status() == "rejected"
    finally:
        hub.execute("UPDATE migrations SET version_number = NULL, merged_at = NULL, merge_commit_sha = NULL WHERE id = %s", (mig,))


def test_estado_do_escopo_e_lido_e_refeito_quando_a_main_muda(hub, provider, cfg):
    hub.execute("DELETE FROM scope_schema")
    while refresh_scope_schema(cfg, hub, provider):
        pass
    row = hub.execute("SELECT * FROM scope_schema WHERE scope = 'whitelabel'").fetchone()
    created = row["columns"]["iam.member.created_at"]
    assert (created["default"], created["nullable"], created["type"]) == ("now()", False, "timestamp with time zone")
    member_id = row["columns"]["iam.member.id"]
    assert member_id["pk"] and not member_id["nullable"]
    idx = {(i["schema"], i["table"], i["name"]): i for i in row["objects"]["indexes"]}
    assert any(i["primary"] and i["columns"] == ["id"] for (s, t, _), i in idx.items() if (s, t) == ("iam", "member"))
    [fk] = [f for f in row["objects"]["foreign_keys"] if f["table"] == "member_login"]
    assert (fk["columns"], fk["references_table"], fk["references_columns"]) == (["member_id"], "iam.member", ["id"])
    assert not refresh_scope_schema(cfg, hub, provider)  # em dia: nada a refazer
    hub.execute("UPDATE scope_schema SET main_version = main_version - 1 WHERE scope = 'whitelabel'")
    hub.execute("UPDATE scope_schema SET objects = objects || '{\"schema_order\": [\"saiu\", \"iam\"]}' WHERE scope = 'whitelabel'")
    assert refresh_scope_schema(cfg, hub, provider)
    order = hub.execute("SELECT objects->'schema_order' AS o FROM scope_schema WHERE scope = 'whitelabel'").fetchone()["o"]
    assert order[:2] == ["saiu", "iam"] and set(order) >= {k.split(".")[0] for k in row["columns"]}
    with cfg.admin_conn() as admin:                       # nenhum banco state_*: o estado vem do modelo da main
        assert admin.execute("SELECT 1 FROM pg_database WHERE datname LIKE 'state\\_%'").fetchone() is None


def test_rotina_diaria_rele_o_schema_sem_versao_nova(hub, provider, cfg, monkeypatch):
    """O schema lido há mais de HUB_DIAGRAM_INTERVAL_HOURS é relido, depois dos escopos que a `main` deixou para trás."""
    from app.checker.run import stale_scopes
    monkeypatch.delenv("HUB_DIAGRAM_INTERVAL_HOURS", raising=False)
    while refresh_scope_schema(cfg, hub, provider):
        pass
    before = hub.execute("SELECT * FROM scope_schema WHERE scope = 'whitelabel'").fetchone()
    hub.execute("UPDATE scope_schema SET taken_at = now() - interval '23 hours' WHERE scope = 'whitelabel'")
    assert stale_scopes(hub)[0] == []                     # ainda não deu um dia
    hub.execute("UPDATE scope_schema SET taken_at = now() - interval '25 hours' WHERE scope = 'whitelabel'")
    monkeypatch.setenv("HUB_DIAGRAM_INTERVAL_HOURS", "0")
    assert stale_scopes(hub)[0] == []                     # desligada
    monkeypatch.delenv("HUB_DIAGRAM_INTERVAL_HOURS")
    hub.execute("INSERT INTO scopes (name) VALUES ('zz_novo')")
    try:
        assert stale_scopes(hub)[0] == ["zz_novo", "whitelabel"]
        while refresh_scope_schema(cfg, hub, provider):
            pass
        after = hub.execute("SELECT *, now() - taken_at < interval '5 minutes' AS fresh FROM scope_schema "
                            "WHERE scope = 'whitelabel'").fetchone()
        assert after["fresh"] and (after["columns"], after["objects"]) == (before["columns"], before["objects"])
        assert stale_scopes(hub)[0] == []
    finally:
        hub.execute("DELETE FROM scope_schema WHERE scope = 'zz_novo'")
        hub.execute("DELETE FROM scopes WHERE name = 'zz_novo'")


def test_set_default_sobre_default_existente_desfaz(hub, provider, cfg):
    # Req. 17: a coluna já tinha default; o rollback automático (DROP DEFAULT) não voltava ao S0.
    ops = {"operations": [{"type": "set_default", "table": "iam.member", "column": "created_at",
                           "default": "'2020-01-01'"},
                          {"type": "add_column", "table": "iam.member", "column": {"name": "apelido", "data_type": "text"}}]}
    req, run, _ = checked(hub, provider, cfg, mode="guided", inp=ops, title="Default sobre default")
    assert req["schema_facts"]["iam.member.created_at"]["default"] == "now()"
    assert run["status"] == "succeeded", run["result"]
    assert steps(run)["desfazer"] == "passed" and steps(run)["reaplicar"] == "passed"
    assert "set default now()" in run["result"]["rollback_sql"].lower()


def test_escopo_cadastrado_tem_o_schema_lido(hub, provider, cfg):
    """GET /scopes lista o escopo cadastrado; o checker lê o schema dele mesmo sem nenhuma requisição no escopo."""
    from app.checker.run import stale_scopes
    hub.execute("INSERT INTO scopes (name) VALUES ('so_escopo')")
    try:
        assert "so_escopo" in stale_scopes(hub)[0]
        while refresh_scope_schema(cfg, hub, provider):
            pass
        assert hub.execute("SELECT 1 FROM scope_schema WHERE scope = 'so_escopo'").fetchone()
    finally:
        hub.execute("DELETE FROM scope_schema WHERE scope = 'so_escopo'")
        hub.execute("DELETE FROM scopes WHERE name = 'so_escopo'")


# --- mais de um checker ao mesmo tempo (app/scaler.py) ------------------------

def test_varios_checkers_dividem_a_fila_e_o_modelo(hub, provider, cfg):
    """4 checkers, sem nenhum modelo pronto: ninguém atropela o modelo que o outro está montando ou copiando."""
    from concurrent.futures import ThreadPoolExecutor
    from app.checker.run import _drop, main_prefix
    dev = hub.execute("SELECT id FROM users WHERE github_id = 1001").fetchone()["id"]
    rids = []
    for i in range(6):
        rids.append(hub.execute("""INSERT INTO requests (requester_id, title, mode, scope, input)
                                   VALUES (%s, 'Vários checkers', 'guided', %s, %s) RETURNING id""",
                                (dev, ("clientea", "whitelabel")[i % 2], Jsonb(add_column(name=f"p{i}")))).fetchone()["id"])
        assert publish_one(hub, provider, only_request_id=rids[-1])
    crs = [r["id"] for r in hub.execute("""SELECT cr.id FROM check_runs cr JOIN migrations m ON m.id = cr.migration_id
                                           WHERE m.request_id = ANY(%s) ORDER BY cr.id""", (rids,)).fetchall()]
    with cfg.admin_conn() as admin:
        for (db,) in admin.execute("SELECT datname FROM pg_database WHERE datname LIKE 'main\\_%' "
                                   "OR datname LIKE 'baseline\\_%'").fetchall():
            _drop(admin, db)

    def one(cr):
        with psycopg.connect(os.environ["HUB_DATABASE_URL"], autocommit=True, row_factory=dict_row,
                             options=CONN_OPTIONS) as c:
            return run_check_one(c, provider, cfg, only_check_run_id=cr)
    with ThreadPoolExecutor(4) as pool:
        assert all(pool.map(one, crs))
    rows = hub.execute("SELECT status, result FROM check_runs WHERE id = ANY(%s)", (crs,)).fetchall()
    assert [r["status"] for r in rows] == ["succeeded"] * 6, [r["result"].get("error") for r in rows]
    with cfg.admin_conn() as admin:
        names = [n for (n,) in admin.execute("SELECT datname FROM pg_database").fetchall()]
    assert not [n for n in names if n.endswith(("_b", "_building")) or n in {f"run_{cr}" for cr in crs}]
    for scope in ("clientea", "whitelabel"):
        assert len([n for n in names if n.startswith(main_prefix(scope))]) == 1


def test_limpeza_nao_apaga_o_modelo_que_outro_esta_montando(hub, cfg):
    from app.checker.run import cleanup_leftovers, main_prefix, template_lock
    name = f"{main_prefix('clientea')}0123456789_v999_b"

    def exists():
        with cfg.admin_conn() as admin:
            return admin.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is not None
    with cfg.admin_conn() as admin:
        admin.execute(f"CREATE DATABASE {name}")
    with template_lock(cfg, main_prefix("clientea")):
        cleanup_leftovers(cfg, hub)
        assert exists()
    cleanup_leftovers(cfg, hub)
    assert not exists()
