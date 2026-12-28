"""Volta de drift de ponta a ponta, no Postgres dos checks: o fluxo do alerta amarelo/vermelho sem o hub em volta.

Para cada cenário de tests/drift_cases.py:
1. o banco "real" sai do esperado (tests/fixtures/drift/lab_base.sql) com o DDL do cenário rodado fora do hub;
2. o drift.py compara o pg_dump dos dois e gera o SQL de volta (`drift.script`);
3. o SQL roda numa cópia do real;
4. o catálogo (schema_catalog) diz se a cópia ficou idêntica ao esperado.

Só roda no container do checker (pg_dump, psql e check-db):
    docker compose run --rm hub-checker pytest tests/test_drift_integration.py
"""
import os
import shutil
import subprocess
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.rows import dict_row

from app import drift, schema_catalog
from app.checker import schema
from app.checker.run import CheckerConfig
from tests.drift_cases import VERMELHO, VOLTA

pytestmark = pytest.mark.skipif(shutil.which("pg_dump") is None or not os.environ.get("HUB_CHECK_DB_PASSWORD"),
                                reason="só no container do checker")

BASE_SQL = Path(__file__).parent / "fixtures" / "drift" / "lab_base.sql"


@pytest.fixture(scope="module")
def lab():
    cfg = CheckerConfig.from_env()
    tag = uuid.uuid4().hex[:8]
    names = {"base": f"drift_base_{tag}", "esp": f"drift_esp_{tag}"}
    created = []

    def admin(stmt):
        with cfg.admin_conn() as c:
            c.execute(stmt)

    def create(name, template=None):
        admin(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)) if template is None else
              sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(sql.Identifier(name), sql.Identifier(template)))
        created.append(name)

    def drop(name):
        admin(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))

    def run_sql(db, text):
        """psql com ON_ERROR_STOP, fora de transação (CONCURRENTLY funciona). Devolve (ok, stderr)."""
        r = subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "-h", cfg.check_host, "-p",
                            str(cfg.check_port), "-U", cfg.check_user, "-d", db],
                           input=text, text=True, capture_output=True, timeout=120,
                           env={**os.environ, "PGPASSWORD": cfg.check_password})
        return r.returncode == 0, r.stderr

    def dump(db):
        return schema.snapshot(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user,
                               password=cfg.check_password, database=db, comments=True, raw=True)

    def catalog(db):
        with psycopg.connect(host=cfg.check_host, port=cfg.check_port, user=cfg.check_user,
                             password=cfg.check_password, dbname=db, row_factory=dict_row) as c:
            return schema_catalog.snapshot(c)

    create(names["base"])
    ok, err = run_sql(names["base"], BASE_SQL.read_text())
    assert ok, err
    create(names["esp"], names["base"])

    class Lab:
        pass

    lab = Lab()
    lab.__dict__.update(names=names, create=create, drop=drop, run_sql=run_sql, dump=dump, catalog=catalog,
                        esp_dump=dump(names["esp"]), esp_catalog=catalog(names["esp"]), tag=tag)
    yield lab
    for name in reversed(created):
        drop(name)


def back(lab, case: str, ddl: str):
    """Roda o cenário e a volta. Devolve (script, aplicou, erro, diferenças da cópia em relação ao esperado)."""
    real, fix = f"drift_real_{lab.tag}_{case}"[:63], f"drift_fix_{lab.tag}_{case}"[:63]
    lab.create(real, lab.names["base"])
    if ddl:
        ok, err = lab.run_sql(real, ddl)
        assert ok, f"o cenário não rodou: {err}"
    try:
        items = drift.compare(lab.dump(real), lab.esp_dump)
        s = drift.script(items)
        lab.create(fix, real)
        ok, err = lab.run_sql(fix, s.sql) if s.sql else (True, "")
        diffs = schema_catalog.compare(lab.esp_catalog, lab.catalog(fix))
        return s, ok, err, diffs
    finally:
        lab.drop(fix)
        lab.drop(real)


@pytest.mark.parametrize("case", list(VOLTA))
def test_volta_ao_esperado(lab, case):
    s, ok, err, diffs = back(lab, case, VOLTA[case])
    detail = f"\n--- SQL gerado:\n{s.sql}\n--- erro:\n{err}\n--- diferenças:\n" + "\n".join(map(str, diffs))
    assert not s.unsupported, f"sem SQL para: {s.unsupported}{detail}"
    assert ok, f"o SQL de volta falhou{detail}"
    assert diffs == [], f"não voltou igual{detail}"
    if not VOLTA[case]:
        assert s.sql == ""


@pytest.mark.parametrize("case", list(VERMELHO))
def test_sem_volta_vira_vermelho(lab, case):
    s, ok, err, diffs = back(lab, case, VERMELHO[case])
    assert not ok or diffs or s.unsupported, "era para não voltar igual (alerta vermelho)"


ACEITA = ["extensao_com_indice", "dominio_aplicado", "funcao_retorno_mudou", "enum_valor_novo", "enum_valor_renomeado",
          "particao_nova", "particao_default", "tabela_nova_bigserial", "detach_particao", "parametros_de_tabela",
          "replica_identity", "statistics_e_storage", "unlogged", "collation", "rls_com_policy",
          "estatistica_estendida", "indice_particionado", "exclusion"]


@pytest.mark.parametrize("case", ACEITA)
def test_manter_leva_o_esperado_ate_o_banco(lab, case):
    """O SQL do "Manter no banco" (accept) rodado no esperado dá o banco com o drift."""
    real, keep = f"drift_real_{lab.tag}_{case}"[:63], f"drift_keep_{lab.tag}_{case}"[:63]
    lab.create(real, lab.names["base"])
    try:
        ok, err = lab.run_sql(real, (VOLTA | VERMELHO)[case])
        assert ok, err
        s = drift.script(drift.compare(lab.dump(real), lab.esp_dump), "accept")
        lab.create(keep, lab.names["base"])
        ok, err = lab.run_sql(keep, s.sql)
        assert not s.unsupported and ok, f"{s.unsupported} {err}\n{s.sql}"
        assert schema_catalog.compare(lab.catalog(real), lab.catalog(keep)) == [], s.sql
    finally:
        lab.drop(keep)
        lab.drop(real)


def test_catalogo_ve_o_que_o_drift_mudou(lab):
    """O juiz também enxerga cada cenário: o real com o drift difere do esperado (menos no sem_drift)."""
    real = f"drift_cat_{lab.tag}"
    lab.create(real, lab.names["base"])
    try:
        ok, err = lab.run_sql(real, VOLTA["comentario"] + "\n" + VOLTA["corpo_funcao_com_espacos"])
        assert ok, err
        kinds = {d.kind for d in schema_catalog.compare(lab.esp_catalog, lab.catalog(real))}
        assert kinds == {"comment", "function"}
    finally:
        lab.drop(real)
