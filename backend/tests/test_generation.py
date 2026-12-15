import pytest
import yaml

from app.generation import GenerationError, generate, slugify


def gen(mode, input, scope="whitelabel", title="Adicionar email em member", request_id=42, facts=None):
    # facts={} por padrão: estado do escopo lido, sem as colunas citadas (vale o rollback automático).
    return generate(request_id=request_id, title=title, mode=mode, scope=scope, input=input, author="dev-ana",
                    facts={} if facts is None else facts)


def test_slugify():
    assert slugify("Adicionar e-mail em Member!") == "adicionar-e-mail-em-member"
    assert slugify("!!!") == "migration"
    assert len(slugify("x" * 30 + " " + "y" * 30)) <= 40


def test_create_table_yaml():
    f = gen("guided", {"operations": [{
        "type": "create_table", "table": "iam.member_email",
        "columns": [
            {"name": "id", "data_type": "bigint", "primary_key": True},
            {"name": "email", "data_type": "varchar(255)", "nullable": False},
            {"name": "created_at", "data_type": "timestamptz", "default": "now()"},
        ],
    }]}, title="Criar member_email")
    assert f.file_path == "changelogs/whitelabel/r42_criar-member-email.yaml"
    cs = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]
    assert cs["id"] == "r42-criar-member-email"
    assert cs["author"] == "dev-ana"
    assert cs["labels"] == "whitelabel"
    ct = cs["changes"][0]["createTable"]
    assert (ct["schemaName"], ct["tableName"]) == ("iam", "member_email")
    cols = {c["column"]["name"]: c["column"] for c in ct["columns"]}
    assert cols["id"]["constraints"] == {"primaryKey": True, "nullable": False}
    assert cols["email"]["constraints"] == {"nullable": False}
    assert cols["created_at"]["defaultValueComputed"] == "now()"
    assert "rollback" not in cs  # createTable tem rollback automático


def test_add_column_client_scope():
    f = gen("guided", {"operations": [{
        "type": "add_column", "table": "iam.member",
        "column": {"name": "email", "data_type": "varchar(255)"},
    }]}, scope="clientea")
    assert f.file_path == "changelogs/clientea/r42_adicionar-email-em-member.yaml"
    cs = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]
    assert cs["labels"] == "clientea"
    assert cs["changes"][0]["addColumn"]["columns"][0]["column"] == {"name": "email", "type": "varchar(255)"}


def test_guided_collects_all_errors():
    with pytest.raises(GenerationError) as e:
        gen("guided", {"operations": [
            {"type": "create_table", "table": "Member", "columns": [
                {"name": "id", "data_type": "bigint"}, {"name": "id", "data_type": "drop table x;"}]},
            {"type": "add_column", "table": "iam.member", "column": {"name": "x", "data_type": "int", "primary_key": True}},
        ]})
    msgs = " | ".join(e.value.errors)
    assert "tabela 'Member' inválida" in msgs
    assert "coluna 'id' repetida" in msgs
    assert "tipo 'drop table x;' inválido" in msgs
    assert "primary_key só é aceito em create_table" in msgs
    assert len(e.value.errors) == 4


def cs_of(f):
    return yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]


def test_sql_em_yaml_com_rollback_separado():
    f = gen("sql", {
        "sql": "CREATE INDEX CONCURRENTLY ix_member_email ON iam.member (email);",
        "rollback_sql": "DROP INDEX CONCURRENTLY iam.ix_member_email;",
    }, title="Índice em email")
    assert f.file_path == "changelogs/whitelabel/r42_indice-em-email.yaml"
    assert f.content.startswith("# Gerado pelo hub")
    cs = cs_of(f)
    assert (cs["id"], cs["author"], cs["labels"]) == ("r42-indice-em-email", "dev-ana", "whitelabel")
    assert cs["runInTransaction"] is False
    assert cs["changes"] == [{"sql": {"sql": "CREATE INDEX CONCURRENTLY ix_member_email ON iam.member (email);"}}]
    assert cs["rollback"] == [{"sql": {"sql": "DROP INDEX CONCURRENTLY iam.ix_member_email;"}}]


def test_bloco_dollar_desliga_o_corte_em_cada_lado():
    f = gen("sql", {"sql": "DO $$ BEGIN PERFORM 1; END $$;", "rollback_sql": "SELECT 1;"})
    cs = cs_of(f)
    assert cs["changes"][0]["sql"]["splitStatements"] is False
    assert "splitStatements" not in cs["rollback"][0]["sql"]
    assert "runInTransaction" not in cs
    # função com $tag$ só no rollback (a reversão de quem criou a função): o corte é desligado só no rollback
    fn = "CREATE FUNCTION iam.f() RETURNS int LANGUAGE plpgsql AS $body$\nDECLARE x int;\nBEGIN x := 1; RETURN x; END\n$body$;"
    cs = cs_of(gen("sql", {"sql": "DROP FUNCTION iam.f();", "rollback_sql": fn}))
    assert "splitStatements" not in cs["changes"][0]["sql"]
    assert cs["rollback"][0]["sql"] == {"splitStatements": False, "sql": fn}


def test_sql_errors():
    with pytest.raises(GenerationError) as e:
        gen("sql", {"sql": "--changeset x:y\nSELECT 1;", "rollback_sql": "   "})
    msgs = " | ".join(e.value.errors)
    assert "rollback_sql vazio" in msgs
    assert "diretiva do Liquibase" in msgs


def test_invalid_scope():
    for scope in ("Foo", "foo:dev", "foo:qa", ""):
        with pytest.raises(GenerationError):
            gen("sql", {"sql": "SELECT 1;", "rollback_sql": "SELECT 1;"}, scope=scope)


@pytest.mark.parametrize("scope", ["whitelabel", "flamengo"])
def test_escopo_e_o_label_e_a_pasta(scope):
    f = gen("sql", {"sql": "SELECT 1;", "rollback_sql": "SELECT 1;"}, scope=scope)
    assert f.file_path.startswith(f"changelogs/{scope}/")
    assert yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]["labels"] == scope


def test_o_que_vale_para_cada_banco():
    from app.generation import covers, target_labels
    assert target_labels("flamengo") == "whitelabel or flamengo"
    assert target_labels("whitelabel") == "whitelabel"
    assert [s for s in ("whitelabel", "flamengo", "botafogo") if covers(s, "flamengo")] == ["whitelabel", "flamengo"]


def add_col(column, **kw):
    return gen("guided", {"operations": [{"type": "add_column", "table": "iam.member", "column": column}]}, **kw)


@pytest.mark.parametrize("default", [
    "now()); DROP TABLE iam.member; --",
    "1; DROP TABLE x",
    "'a'' ; drop table x; --",
    "'sem fechar",
    "pg_sleep(10)",
    "(select 1)",
    "'a\\'",
])
def test_default_rejeita_injecao(default):
    with pytest.raises(GenerationError) as e:
        add_col({"name": "x", "data_type": "text", "default": default})
    assert "não aceito" in e.value.errors[0]


@pytest.mark.parametrize("default", [
    "0", "-1.5", "'ativo'", "'it''s'", "''", "true", "FALSE", "null",
    "now()", "NOW()", "current_date", "current_time", "localtime", "current_timestamp", "gen_random_uuid()",
])
def test_default_aceita_literal_e_funcao(default):
    f = add_col({"name": "x", "data_type": "text", "default": default})
    col = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]["changes"][0]["addColumn"]["columns"][0]
    assert col["column"]["defaultValueComputed"] == default


@pytest.mark.parametrize("data_type", ["numeric(10,2)", "numeric(10, 2)", "text[]", "varchar(255)[]",
                                       "timestamp with time zone", "double precision"])
def test_tipos_validos(data_type):
    add_col({"name": "x", "data_type": data_type})


@pytest.mark.parametrize("data_type", ["int;", "varchar(", "text) ; drop", "", "1int"])
def test_tipos_invalidos(data_type):
    with pytest.raises(GenerationError):
        add_col({"name": "x", "data_type": data_type})


def test_titulo_com_acento_e_quebra_de_linha():
    f = add_col({"name": "x", "data_type": "text"}, title="Coluna de situação\npara o sócio")
    assert f.file_path.endswith("_coluna-de-situacao-para-o-socio.yaml")
    cs = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]
    assert cs["comment"] == "Coluna de situação para o sócio"


def test_varias_operacoes_num_changeset():
    f = gen("guided", {"operations": [
        {"type": "create_table", "table": "iam.a", "columns": [{"name": "id", "data_type": "bigint", "primary_key": True}]},
        {"type": "add_column", "table": "iam.member", "column": {"name": "a_id", "data_type": "bigint"}},
        {"type": "add_column", "table": "iam.member", "column": {"name": "b", "data_type": "text"}},
    ]})
    changes = yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]["changes"]
    assert [list(c)[0] for c in changes] == ["createTable", "addColumn", "addColumn"]


def test_add_column_repetido():
    op = {"type": "add_column", "table": "iam.member", "column": {"name": "b", "data_type": "text"}}
    with pytest.raises(GenerationError) as e:
        gen("guided", {"operations": [op, op]})
    assert "mais de uma vez" in e.value.errors[0]


def test_sql_varios_comandos_e_rollback_multilinha():
    sql_ = "ALTER TABLE iam.member ADD COLUMN a int;\nALTER TABLE iam.member ADD COLUMN b int;"
    rb = "ALTER TABLE iam.member DROP COLUMN b;\n\nALTER TABLE iam.member DROP COLUMN a;"
    f = gen("sql", {"sql": sql_, "rollback_sql": rb})
    cs = cs_of(f)
    assert cs["changes"][0]["sql"]["sql"] == sql_ and cs["rollback"][0]["sql"]["sql"] == rb   # o texto vai inteiro
    assert "sql: |" in f.content                                                            # várias linhas em bloco
    assert "runInTransaction" not in cs


def test_concurrently_so_no_rollback():
    f = gen("sql", {"sql": "DROP INDEX CONCURRENTLY iam.ix_a;", "rollback_sql": "CREATE INDEX CONCURRENTLY ix_a ON iam.a (id);"})
    assert cs_of(f)["runInTransaction"] is False


def test_slug_vazio_e_longo():
    f = add_col({"name": "x", "data_type": "text"}, title="???")
    assert f.file_path.endswith("r42_migration.yaml")


# --- operações do modo guiado com rollback automático ---------------------------------

def change_of(op):
    cs = yaml.safe_load(gen("guided", {"operations": [op]}).content)["databaseChangeLog"][0]["changeSet"]
    assert "rollback" not in cs   # todas têm rollback automático
    [change] = cs["changes"]
    return change


@pytest.mark.parametrize("op, expected", [
    ({"type": "create_index", "table": "iam.member", "columns": ["name", "created_at"], "name": "ix_member_name"},
     {"createIndex": {"schemaName": "iam", "tableName": "member", "indexName": "ix_member_name", "unique": False,
                      "columns": [{"column": {"name": "name"}}, {"column": {"name": "created_at"}}]}}),
    ({"type": "create_index", "table": "iam.member", "columns": ["name"], "name": "ux_member_name", "unique": True},
     {"createIndex": {"schemaName": "iam", "tableName": "member", "indexName": "ux_member_name", "unique": True,
                      "columns": [{"column": {"name": "name"}}]}}),
    ({"type": "add_foreign_key", "table": "iam.member_login", "columns": ["member_id"],
      "references_table": "iam.member", "references_columns": ["id"], "name": "fk_login_member"},
     {"addForeignKeyConstraint": {"baseTableSchemaName": "iam", "baseTableName": "member_login",
                                  "baseColumnNames": "member_id", "referencedTableSchemaName": "iam",
                                  "referencedTableName": "member", "referencedColumnNames": "id",
                                  "constraintName": "fk_login_member", "validate": False}}),
    ({"type": "add_unique", "table": "iam.member", "columns": ["name", "id"], "name": "uq_member_name"},
     {"addUniqueConstraint": {"schemaName": "iam", "tableName": "member", "columnNames": "name, id",
                              "constraintName": "uq_member_name"}}),
    ({"type": "add_primary_key", "table": "iam.tag", "columns": ["id"], "name": "pk_tag"},
     {"addPrimaryKey": {"schemaName": "iam", "tableName": "tag", "columnNames": "id", "constraintName": "pk_tag"}}),
    ({"type": "set_not_null", "table": "iam.member", "column": "name"},
     {"addNotNullConstraint": {"schemaName": "iam", "tableName": "member", "columnName": "name"}}),
    ({"type": "drop_not_null", "table": "iam.member", "column": "name"},
     {"dropNotNullConstraint": {"schemaName": "iam", "tableName": "member", "columnName": "name"}}),
    ({"type": "set_default", "table": "iam.member", "column": "name", "default": "'sem nome'"},
     {"addDefaultValue": {"schemaName": "iam", "tableName": "member", "columnName": "name",
                          "defaultValueComputed": "'sem nome'"}}),
    ({"type": "rename_column", "table": "iam.member", "column": "name", "new_name": "nome"},
     {"renameColumn": {"schemaName": "iam", "tableName": "member", "oldColumnName": "name", "newColumnName": "nome"}}),
    ({"type": "rename_table", "table": "iam.member", "new_name": "membro"},
     {"renameTable": {"schemaName": "iam", "oldTableName": "member", "newTableName": "membro"}}),
    ({"type": "create_sequence", "sequence": "iam.code_seq", "start": 1000, "increment": 5},
     {"createSequence": {"schemaName": "iam", "sequenceName": "code_seq", "startValue": 1000, "incrementBy": 5}}),
    ({"type": "create_sequence", "sequence": "iam.code_seq"},
     {"createSequence": {"schemaName": "iam", "sequenceName": "code_seq"}}),
    ({"type": "rename_sequence", "sequence": "iam.code_seq", "new_name": "codigo_seq"},
     {"renameSequence": {"schemaName": "iam", "oldSequenceName": "code_seq", "newSequenceName": "codigo_seq"}}),
])
def test_operacoes_com_rollback_automatico(op, expected):
    assert change_of(op) == expected


@pytest.mark.parametrize("op, message", [
    ({"type": "create_index", "table": "iam.member", "columns": [], "name": "ix"}, "ao menos uma coluna"),
    ({"type": "create_index", "table": "iam.member", "columns": ["name", "name"], "name": "ix"}, "coluna 'name' repetida"),
    ({"type": "create_index", "table": "iam.member", "columns": ["name"], "name": "Ix-Name"}, "nome do índice 'Ix-Name' inválido"),
    ({"type": "add_foreign_key", "table": "iam.a", "columns": ["x", "y"], "references_table": "iam.b",
      "references_columns": ["id"], "name": "fk"}, "mesma quantidade"),
    ({"type": "add_foreign_key", "table": "iam.a", "columns": ["x"], "references_table": "b",
      "references_columns": ["id"], "name": "fk"}, "tabela 'b' inválida"),
    ({"type": "set_default", "table": "iam.member", "column": "name", "default": "1); DROP TABLE x; --"}, "não aceito"),
    ({"type": "rename_column", "table": "iam.member", "column": "name", "new_name": "nome completo"}, "novo nome 'nome completo' inválido"),
    ({"type": "create_sequence", "sequence": "code_seq"}, "sequência 'code_seq' inválida"),
    ({"type": "create_sequence", "sequence": "iam.s", "increment": 0}, "diferente de 0"),
    ({"type": "create_view", "table": "iam.v"}, "operação não suportada"),
])
def test_operacoes_invalidas(op, message):
    with pytest.raises(GenerationError) as e:
        gen("guided", {"operations": [op]})
    assert message in " | ".join(e.value.errors)


# --- estado anterior da coluna (facts) -----------------------------------------------

def changeset_of(ops, facts):
    return yaml.safe_load(gen("guided", {"operations": ops}, facts=facts).content)["databaseChangeLog"][0]["changeSet"]


DEFAULT_OP = {"type": "set_default", "table": "public.plan", "column": "active", "default": "false"}


def test_set_default_com_default_anterior_gera_rollback_explicito():
    # Req. 17: a coluna tinha DEFAULT true; o automático do Liquibase (dropDefaultValue) deixava sem default.
    cs = changeset_of([DEFAULT_OP], {"public.plan.active": {"default": "true", "nullable": True}})
    assert cs["rollback"] == [{"addDefaultValue": {"schemaName": "public", "tableName": "plan",
                                                   "columnName": "active", "defaultValueComputed": "true"}}]


def test_set_default_sem_default_anterior_fica_no_automatico():
    cs = changeset_of([DEFAULT_OP], {"public.plan.active": {"default": None, "nullable": True}})
    assert "rollback" not in cs


def test_coluna_fora_do_estado_fica_no_automatico():
    assert "rollback" not in changeset_of([DEFAULT_OP], {})


PK_OP = {"type": "add_primary_key", "table": "public.bi", "columns": ["idpessoa"], "name": "pk_bi"}


def test_pk_em_coluna_que_aceita_nulo_volta_a_aceitar_nulo_no_rollback():
    # Req. 42: o Postgres torna a coluna da PK NOT NULL; o automático (DROP CONSTRAINT) não voltava o nulo.
    cs = changeset_of([PK_OP], {"public.bi.idpessoa": {"default": None, "nullable": True}})
    assert cs["rollback"] == [
        {"dropPrimaryKey": {"schemaName": "public", "tableName": "bi", "constraintName": "pk_bi"}},
        {"dropNotNullConstraint": {"schemaName": "public", "tableName": "bi", "columnName": "idpessoa"}},
    ]


def test_pk_em_coluna_ja_not_null_fica_no_automatico():
    assert "rollback" not in changeset_of([PK_OP], {"public.bi.idpessoa": {"default": None, "nullable": False}})
    # tornada obrigatória antes, na própria requisição: o inverso do set_not_null já devolve o nulo
    not_null = {"type": "set_not_null", "table": "public.bi", "column": "idpessoa"}
    assert "rollback" not in changeset_of([not_null, PK_OP], {"public.bi.idpessoa": {"default": None, "nullable": True}})


def test_pk_numa_coluna_criada_na_requisicao_usa_a_nulabilidade_dela():
    ops = [{"type": "add_column", "table": "public.bi", "column": {"name": "code", "data_type": "text"}},
           {**PK_OP, "columns": ["code"]}]
    cs = changeset_of(ops, {})
    assert cs["rollback"] == [
        {"dropPrimaryKey": {"schemaName": "public", "tableName": "bi", "constraintName": "pk_bi"}},
        {"dropNotNullConstraint": {"schemaName": "public", "tableName": "bi", "columnName": "code"}},
        {"dropColumn": {"schemaName": "public", "tableName": "bi", "columnName": "code"}},
    ]


def test_rollback_explicito_desfaz_todas_as_operacoes_na_ordem_reversa():
    ops = [
        {"type": "create_table", "table": "iam.tag", "columns": [{"name": "id", "data_type": "bigint"}]},
        {"type": "add_column", "table": "iam.tag", "column": {"name": "code", "data_type": "text"}},
        {"type": "create_index", "table": "iam.tag", "columns": ["code"], "name": "ix_tag_code"},
        {"type": "add_foreign_key", "table": "iam.tag", "columns": ["id"], "references_table": "iam.member",
         "references_columns": ["id"], "name": "fk_tag_member"},
        {"type": "add_unique", "table": "iam.tag", "columns": ["code"], "name": "uq_tag_code"},
        {"type": "add_primary_key", "table": "iam.tag", "columns": ["id"], "name": "pk_tag"},
        {"type": "set_not_null", "table": "iam.tag", "column": "code"},
        {"type": "drop_not_null", "table": "iam.tag", "column": "code"},
        DEFAULT_OP,
        {"type": "rename_column", "table": "iam.tag", "column": "code", "new_name": "codigo"},
        {"type": "rename_table", "table": "iam.tag", "new_name": "etiqueta"},
        {"type": "create_sequence", "sequence": "iam.s"},
        {"type": "rename_sequence", "sequence": "iam.s", "new_name": "s2"},
    ]
    cs = changeset_of(ops, {"public.plan.active": {"default": "true", "nullable": True}})
    t = {"schemaName": "iam", "tableName": "tag"}
    assert cs["rollback"] == [
        {"renameSequence": {"schemaName": "iam", "oldSequenceName": "s2", "newSequenceName": "s"}},
        {"dropSequence": {"schemaName": "iam", "sequenceName": "s"}},
        {"renameTable": {"schemaName": "iam", "oldTableName": "etiqueta", "newTableName": "tag"}},
        {"renameColumn": {**t, "oldColumnName": "codigo", "newColumnName": "code"}},
        {"addDefaultValue": {"schemaName": "public", "tableName": "plan", "columnName": "active",
                             "defaultValueComputed": "true"}},
        {"addNotNullConstraint": {**t, "columnName": "code"}},
        {"dropNotNullConstraint": {**t, "columnName": "code"}},
        {"dropPrimaryKey": {**t, "constraintName": "pk_tag"}},
        {"dropNotNullConstraint": {**t, "columnName": "id"}},  # id nasceu aceitando nulo; a PK o tornou NOT NULL
        {"dropUniqueConstraint": {**t, "constraintName": "uq_tag_code"}},
        {"dropForeignKeyConstraint": {"baseTableSchemaName": "iam", "baseTableName": "tag",
                                      "constraintName": "fk_tag_member"}},
        {"dropIndex": {**t, "indexName": "ix_tag_code"}},
        {"dropColumn": {**t, "columnName": "code"}},
        {"dropTable": t},
    ]


@pytest.mark.parametrize("op, nullable, message", [
    ({"type": "set_not_null", "table": "public.plan", "column": "active"}, False, "já é NOT NULL"),
    ({"type": "drop_not_null", "table": "public.plan", "column": "active"}, True, "já aceita nulo"),
])
def test_not_null_que_nao_muda_nada_e_recusado(op, nullable, message):
    with pytest.raises(GenerationError) as e:
        gen("guided", {"operations": [op]}, facts={"public.plan.active": {"default": None, "nullable": nullable}})
    assert message in " | ".join(e.value.errors)


def test_not_null_que_muda_passa():
    op = {"type": "set_not_null", "table": "public.plan", "column": "active"}
    assert "rollback" not in changeset_of([op], {"public.plan.active": {"default": None, "nullable": True}})


def test_sem_estado_lido_recusa_so_quem_precisa():
    with pytest.raises(GenerationError) as e:
        generate(request_id=1, title="x", mode="guided", scope="whitelabel", input={"operations": [DEFAULT_OP]},
                 author="dev-ana", facts=None)
    assert "estado do schema" in e.value.errors[0]
    # add_column não precisa do estado
    generate(request_id=1, title="x", mode="guided", scope="whitelabel", author="dev-ana", facts=None,
             input={"operations": [{"type": "add_column", "table": "iam.member",
                                    "column": {"name": "email", "data_type": "text"}}]})


def test_pk_em_coluna_serial_nova_nao_tira_o_not_null_no_rollback():
    """serial nasce NOT NULL (identity): DROP NOT NULL nela, no rollback, falha no Postgres."""
    f = gen("guided", {"operations": [
        {"type": "add_column", "table": "iam.log", "column": {"name": "id", "data_type": "bigserial"}},
        {"type": "add_primary_key", "table": "iam.log", "columns": ["id"], "name": "pk_log"},
    ]}, title="PK no log", facts={})
    assert "dropNotNullConstraint" not in f.content


def test_serial_e_obrigatorio_e_sem_default():
    f = gen("guided", {"operations": [{"type": "create_table", "table": "iam.ticket", "columns": [
        {"name": "id", "data_type": "bigserial", "primary_key": True},
        {"name": "codigo", "data_type": "serial"},
    ]}]}, title="Criar ticket")
    cols = {c["column"]["name"]: c["column"] for c in
            yaml.safe_load(f.content)["databaseChangeLog"][0]["changeSet"]["changes"][0]["createTable"]["columns"]}
    assert (cols["id"]["type"], cols["id"]["autoIncrement"]) == ("bigint", True)
    assert cols["codigo"] == {"name": "codigo", "type": "integer", "autoIncrement": True, "constraints": {"nullable": False}}
    with pytest.raises(GenerationError, match="numeração é automática"):
        gen("guided", {"operations": [{"type": "add_column", "table": "iam.member",
                                       "column": {"name": "n", "data_type": "serial", "default": "1"}}]})
