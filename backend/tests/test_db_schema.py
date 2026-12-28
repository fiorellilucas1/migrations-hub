"""Testes do schema do banco do hub (changesets em db/changelog).

Cada teste roda numa transação que é desfeita no fim, então nada fica gravado. Uma violação
esperada é conferida pelo NOME da constraint, que é a convenção do projeto (pk_, fk_, uq_, ck_).
"""
import os
import uuid

import psycopg
import pytest
from psycopg import errors
from psycopg.rows import dict_row

from app.db import CONN_OPTIONS, SCHEMAS


@pytest.fixture()
def db():
    with psycopg.connect(os.environ["HUB_DATABASE_URL"], row_factory=dict_row,
                         options=CONN_OPTIONS) as conn:
        yield conn
        conn.rollback()


def violates(db, exc, constraint, sql, params=()):
    """Roda `sql` num savepoint e confere que falha com `exc` na constraint `constraint`."""
    with pytest.raises(exc) as e:
        with db.transaction():
            db.execute(sql, params)
    if constraint:
        assert e.value.diag.constraint_name == constraint
    return e.value


def one(db, sql, params=()):
    return db.execute(sql, params).fetchone()


@pytest.fixture()
def base(db):
    """Um dev, um dba que aprova, um banco de destino e uma requisição com uma migration."""
    gid = uuid.uuid4().int % 10**9 + 2 * 10**9
    dev = one(db, "INSERT INTO users (github_id, github_login, role) VALUES (%s, 'd', 'dev') RETURNING id", (gid,))["id"]
    dba = one(db, "INSERT INTO users (github_id, github_login, role, can_approve) VALUES (%s, 'b', 'dba', true) RETURNING id",
              (gid + 1,))["id"]
    tdb = one(db, "INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'dev', 's') RETURNING id",
              (f"c{gid}",))["id"]
    req = one(db, """INSERT INTO requests (requester_id, title, mode, scope, input)
                     VALUES (%s, 't', 'sql', 'whitelabel', '{}') RETURNING id""", (dev,))["id"]
    mig = one(db, """INSERT INTO migrations (request_id, changeset_id, file_path, scope, commit_sha)
                     VALUES (%s, 'cs', 'f.sql', 'whitelabel', %s) RETURNING id""", (req, "a" * 40))["id"]
    return {"dev": dev, "dba": dba, "tdb": tdb, "req": req, "mig": mig}


# --- users -----------------------------------------------------------------

def test_users_papel_e_aprovacao(db, base):
    violates(db, errors.CheckViolation, "ck_users_role",
             "INSERT INTO users (github_id, github_login, role) VALUES (-1, 'x', 'manager')")
    violates(db, errors.CheckViolation, "ck_users_can_approve_only_dba",
             "INSERT INTO users (github_id, github_login, role, can_approve) VALUES (-2, 'x', 'dev', true)")
    gid = one(db, "SELECT github_id FROM users WHERE id = %s", (base["dev"],))["github_id"]
    violates(db, errors.UniqueViolation, "uq_users_github_id",
             "INSERT INTO users (github_id, github_login, role) VALUES (%s, 'x', 'dev')", (gid,))
    violates(db, errors.CheckViolation, "ck_users_viewer_read_only",
             "INSERT INTO users (github_id, github_login, role, can_deploy_prod) VALUES (-3, 'x', 'viewer', true)")


def test_hub_app_so_acrescenta_no_historico_de_permissoes(db, base):
    db.execute("SET LOCAL ROLE hub_app")
    db.execute("INSERT INTO user_permission_changes (user_id, changed_by, field, old_value, new_value) "
               "VALUES (%s, %s, 'can_merge', 'false', 'true')", (base["dev"], base["dba"]))
    violates(db, errors.InsufficientPrivilege, None, "UPDATE user_permission_changes SET new_value = 'x'")
    violates(db, errors.InsufficientPrivilege, None, "DELETE FROM user_permission_changes")


def test_linter(db, base):
    violates(db, errors.CheckViolation, "ck_lint_levels_irreversible_on",
             "INSERT INTO lint_levels (rule_key, level) VALUES ('irreversible', 'off')")
    violates(db, errors.CheckViolation, "ck_lint_house_rules_target",
             "INSERT INTO lint_house_rules (key, name, target, kind, pattern) VALUES ('casa-x', 'x', 'banco', 'name', 'x')")
    violates(db, errors.CheckViolation, "ck_lint_house_rules_pattern",
             "INSERT INTO lint_house_rules (key, name, target, kind, pattern) VALUES ('casa-x', 'x', 'table', 'has_pk', '')")
    db.execute("SET LOCAL ROLE hub_app")
    db.execute("INSERT INTO lint_rule_changes (rule_key, new, changed_by) VALUES ('x', '{}', %s)", (base["dba"],))
    violates(db, errors.InsufficientPrivilege, None, "DELETE FROM lint_rule_changes")


# --- target_databases ------------------------------------------------------

def test_target_databases(db, base):
    client = one(db, "SELECT client FROM target_databases WHERE id = %s", (base["tdb"],))["client"]
    violates(db, errors.UniqueViolation, "uq_target_databases_client_environment",
             "INSERT INTO target_databases (client, environment, connection_ref) VALUES (%s, 'dev', 's')", (client,))
    violates(db, errors.CheckViolation, "ck_target_databases_environment",
             "INSERT INTO target_databases (client, environment, connection_ref) VALUES ('z', 'hml', 's')")
    violates(db, errors.CheckViolation, "ck_target_databases_client",
             "INSERT INTO target_databases (client, environment, connection_ref) VALUES ('Cliente A', 'dev', 's')")
    violates(db, errors.CheckViolation, "ck_target_databases_wave",
             "INSERT INTO target_databases (client, environment, wave, connection_ref) VALUES ('z', 'dev', 0, 's')")


# --- requests --------------------------------------------------------------

def test_requests(db, base):
    sql = "INSERT INTO requests (requester_id, title, mode, scope, input) VALUES (%s, %s, %s, %s, '{}')"
    violates(db, errors.CheckViolation, "ck_requests_mode", sql, (base["dev"], "t", "yaml", "whitelabel"))
    violates(db, errors.CheckViolation, "ck_requests_scope", sql, (base["dev"], "t", "sql", "Foo"))
    violates(db, errors.CheckViolation, "ck_requests_scope", sql, (base["dev"], "t", "sql", "foo:qa"))
    violates(db, errors.CheckViolation, "ck_requests_title", sql, (base["dev"], "  ", "sql", "whitelabel"))
    violates(db, errors.ForeignKeyViolation, "fk_requests_requester_id", sql, (-1, "t", "sql", "whitelabel"))
    violates(db, errors.NotNullViolation, None,
             "INSERT INTO requests (requester_id, title, mode, input) VALUES (%s, 't', 'sql', '{}')", (base["dev"],))
    violates(db, errors.CheckViolation, "ck_requests_status",
             "UPDATE requests SET status = 'cancelled' WHERE id = %s", (base["req"],))
    violates(db, errors.CheckViolation, "ck_requests_jira_key",
             "UPDATE requests SET jira_issue_key = 'db-1', jira_issue_summary = 's' WHERE id = %s", (base["req"],))
    violates(db, errors.CheckViolation, "ck_requests_jira_pair",
             "UPDATE requests SET jira_issue_key = 'DB-1' WHERE id = %s", (base["req"],))


# --- migrations e versão ---------------------------------------------------

MIG = """INSERT INTO migrations (request_id, changeset_id, file_path, scope, commit_sha)
         VALUES (%s, 'cs', 'f.sql', %s, %s) RETURNING id"""


def merge(db, mig_id, sha="c" * 40):
    return one(db, """UPDATE migrations SET version_number = nextval('migration_version_seq'),
                      merged_at = now(), merge_commit_sha = %s WHERE id = %s RETURNING version_number""",
               (sha, mig_id))


def test_migrations_constraints(db, base):
    violates(db, errors.CheckViolation, "ck_migrations_scope", MIG, (base["req"], "client:", "b" * 40))
    violates(db, errors.CheckViolation, "ck_migrations_commit_sha", MIG, (base["req"], "whitelabel", "abc"))
    violates(db, errors.UniqueViolation, "uq_migrations_request_id_commit_sha", MIG, (base["req"], "whitelabel", "a" * 40))
    violates(db, errors.CheckViolation, "ck_migrations_merge_fields",
             "UPDATE migrations SET version_number = 99 WHERE id = %s", (base["mig"],))


def test_merge_um_por_requisicao_e_versao_unica(db, base):
    other = one(db, MIG, (base["req"], "whitelabel", "b" * 40))["id"]
    v1 = merge(db, base["mig"])["version_number"]
    with pytest.raises(errors.UniqueViolation) as e:
        with db.transaction():
            merge(db, other)
    assert e.value.diag.constraint_name == "uq_migrations_one_merged_per_request"
    violates(db, errors.UniqueViolation, "uq_migrations_version_number",
             "UPDATE migrations SET version_number = %s, merged_at = now(), merge_commit_sha = %s WHERE id = %s",
             (v1, "d" * 40, other))


# --- check_runs e decisions ------------------------------------------------

def test_check_runs_status(db, base):
    violates(db, errors.CheckViolation, "ck_check_runs_status",
             "INSERT INTO check_runs (migration_id, status) VALUES (%s, 'done')", (base["mig"],))


def test_decisions(db, base):
    cr = one(db, "INSERT INTO check_runs (migration_id, status) VALUES (%s, 'failed') RETURNING id", (base["mig"],))["id"]
    ins = "INSERT INTO decisions (migration_id, decision, origin, user_id, check_run_id, reason) VALUES (%s, %s, %s, %s, %s, %s)"
    db.execute(ins, (base["mig"], "rejected", "automatic", None, cr, "lint"))
    db.execute(ins, (base["mig"], "approved", "dba", base["dba"], None, "ok"))
    violates(db, errors.CheckViolation, "ck_decisions_origin", ins, (base["mig"], "approved", "dba", None, None, "ok"))
    violates(db, errors.CheckViolation, "ck_decisions_origin", ins, (base["mig"], "rejected", "automatic", None, None, "x"))
    violates(db, errors.CheckViolation, "ck_decisions_reason", ins, (base["mig"], "approved", "dba", base["dba"], None, " "))
    violates(db, errors.CheckViolation, "ck_decisions_decision", ins, (base["mig"], "maybe", "dba", base["dba"], None, "x"))


def test_hub_app_so_insere_em_decisions(db, base):
    ins = "INSERT INTO decisions (migration_id, decision, origin, user_id, reason) VALUES (%s, 'approved', 'dba', %s, 'ok')"
    db.execute("SET LOCAL ROLE hub_app")
    db.execute(ins, (base["mig"], base["dba"]))                    # insert pode
    violates(db, errors.InsufficientPrivilege, None, "UPDATE decisions SET reason = 'x'")
    violates(db, errors.InsufficientPrivilege, None, "DELETE FROM decisions")
    db.execute("UPDATE requests SET title = 'pode' WHERE id = %s", (base["req"],))  # outras tabelas: update pode
    violates(db, errors.InsufficientPrivilege, None, "DELETE FROM requests WHERE id = %s", (base["req"],))


# --- deployments e estado calculado ----------------------------------------

def test_deployments_e_applied_migrations(db, base):
    v = merge(db, base["mig"])["version_number"]
    dep = "INSERT INTO deployments (migration_id, target_database_id, kind, status, executed_by) VALUES (%s, %s, %s, %s, %s)"
    violates(db, errors.CheckViolation, "ck_deployments_kind", dep, (base["mig"], base["tdb"], "undo", "queued", base["dba"]))
    violates(db, errors.CheckViolation, "ck_deployments_status", dep, (base["mig"], base["tdb"], "apply", "ok", base["dba"]))

    def applied():
        return db.execute("SELECT version_number FROM applied_migrations WHERE target_database_id = %s",
                          (base["tdb"],)).fetchall()

    db.execute(dep, (base["mig"], base["tdb"], "apply", "failed", base["dba"]))
    assert applied() == []                                    # falha não conta
    db.execute(dep, (base["mig"], base["tdb"], "apply", "succeeded", base["dba"]))
    assert applied() == [{"version_number": v}]
    db.execute(dep, (base["mig"], base["tdb"], "rollback", "succeeded", base["dba"]))
    assert applied() == []                                    # o último sucesso foi um rollback
    db.execute(dep, (base["mig"], base["tdb"], "apply", "succeeded", base["dba"]))
    assert applied() == [{"version_number": v}]


# --- permissões dos serviços (hub_app) -------------------------------------

def test_hub_app_enxerga_tudo(db):
    """Os serviços entram como membros do hub_app: schema, tabela, view ou sequência nova sem GRANT quebraria em
    produção. Sequências de coluna identity não precisam de permissão própria."""
    schemas = list(SCHEMAS)
    sem_uso = [s for s in schemas if not one(db, "SELECT has_schema_privilege('hub_app', %s, 'USAGE') AS ok", (s,))["ok"]]
    sem_leitura = db.execute("""SELECT c.oid::regclass::text AS name FROM pg_class c
                                WHERE c.relnamespace::regnamespace::text = ANY(%s) AND c.relkind IN ('r', 'v')
                                AND NOT has_table_privilege('hub_app', c.oid, 'SELECT')""", (schemas,)).fetchall()
    sem_nextval = db.execute("""SELECT c.oid::regclass::text AS name FROM pg_class c
                                WHERE c.relnamespace::regnamespace::text = ANY(%s)
                                AND c.relkind = 'S' AND CASE WHEN c.relkind = 'S' THEN NOT has_sequence_privilege('hub_app', c.oid, 'USAGE') END
                                AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'i')""",
                             (schemas,)).fetchall()
    assert sem_uso == [] and sem_leitura == [] and sem_nextval == []


# --- schemas (um por assunto) ----------------------------------------------

def test_search_path_tem_todos_os_schemas(db):
    """As consultas citam a tabela sem o schema: um schema fora do SCHEMAS (app/db.py) deixaria as tabelas dele
    invisíveis para os serviços. O public é só do Liquibase (databasechangelog)."""
    no_banco = {r["s"] for r in db.execute("""SELECT nspname AS s FROM pg_namespace
                                             WHERE nspname NOT LIKE 'pg\\_%' AND nspname NOT IN ('information_schema', 'public')""")}
    assert no_banco == set(SCHEMAS)


def test_nome_de_tabela_nao_se_repete_entre_schemas(db):
    """Com o mesmo nome em dois schemas, a consulta pegaria o primeiro do search_path, sem avisar."""
    repetidos = db.execute("""SELECT relname, count(*) FROM pg_class
                              WHERE relnamespace::regnamespace::text = ANY(%s) AND relkind IN ('r', 'v', 'S')
                              GROUP BY relname HAVING count(*) > 1""", (list(SCHEMAS),)).fetchall()
    assert repetidos == []


def test_funcoes_acham_as_tabelas_sem_search_path(db, base):
    """O corpo das funções é texto e não acompanha uma tabela que muda de schema: tem que citar o schema dela."""
    db.execute("SET LOCAL search_path = ''")
    r = one(db, "SELECT flow.check_batch_status(%s) AS c, flow.release_label(-1) AS r, flow.target_version(%s) AS t",
            (base["mig"], base["tdb"]))
    assert r == {"c": None, "r": None, "t": None}
