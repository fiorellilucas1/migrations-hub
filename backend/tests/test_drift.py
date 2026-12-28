"""Drift puro: dumps de verdade (pg_dump 16) de um banco fictício, antes e depois de mudanças feitas fora do hub.

Os fixtures saíram de tests/fixtures/drift/base.sql (o esperado) e base.sql + drift.sql (a foto). A volta
completa (aplicar os SQLs gerados e comparar de novo) roda no teste de integração do deployer.
"""
import re
from pathlib import Path

from app import drift

FIX = Path(__file__).parent / "fixtures" / "drift"
PHOTO = (FIX / "photo.dump.sql").read_text()
EXPECTED = (FIX / "expected.dump.sql").read_text()


def items(ignore=None):
    return {i.object_key: i for i in drift.compare(PHOTO, EXPECTED, ignore)}


def test_parse_tira_o_ruido_e_as_tabelas_do_liquibase():
    blocks = drift.parse(PHOTO + "\n--\n-- Name: databasechangelog; Type: TABLE; Schema: public; Owner: -\n--\n\n"
                                 "CREATE TABLE public.databasechangelog (id text);\n")
    assert all("databasechangelog" not in b.ddl for b in blocks)
    assert all(not b.ddl.startswith(("SET ", "\\restrict", "--")) for b in blocks)
    func = next(b for b in blocks if b.type == "FUNCTION" and b.name == "f_up()")
    assert "-- comentário dentro da função" in func.ddl          # comentário no corpo da função fica


def _dump(columns, *more):
    table = "CREATE TABLE public.t (\n    " + ",\n    ".join(columns) + "\n);"
    blocks = [("t", "TABLE", table), *more]
    return "\n\n".join(f"--\n-- Name: {n}; Type: {t}; Schema: public; Owner: -\n--\n\n{ddl}" for n, t, ddl in blocks)


def test_already_there():
    index = ("ix_t_b", "INDEX", "CREATE INDEX ix_t_b ON public.t USING btree (b);")
    before, after = _dump(["a integer"]), _dump(["a integer", "b text"], index)
    there = drift.already_there
    assert there(after, before, after)
    assert there(_dump(["a integer", "c date", "b text"], index), before, after)      # outra coluna feita na mão não atrapalha
    assert not there(_dump(["a integer", "b text"]), before, after)                   # falta o índice
    assert not there(_dump(["a integer", "b integer"], index), before, after)         # outro tipo
    assert not there(before, before, after)
    assert there(before, after, before) and not there(after, after, before)           # versão que apaga
    assert not there(after, after, after)                                             # só dados: não dá para saber


def test_sem_diferenca_nao_ha_item():
    assert drift.compare(EXPECTED, EXPECTED) == []


def test_itens_por_objeto_com_a_tabela_agrupando_o_que_e_dela():
    got = items()
    assert {k: (i.kind, i.object_type) for k, i in got.items()} == {
        "iam.extra": ("extra", "TABLE"),
        "iam.tmp_x": ("extra", "TABLE"),
        "iam.loose_seq": ("extra", "SEQUENCE"),
        "iam.member": ("changed", "TABLE"),
        "iam.member_login": ("changed", "TABLE"),
        "iam.soma(integer, integer)": ("extra", "FUNCTION"),
        "iam.v_members": ("changed", "VIEW"),
    }
    assert "iam.tmp_x" not in items(["iam.tmp_*"])


def test_tabela_a_mais():
    i = items()["iam.extra"]
    assert i.revert_sql == "DROP TABLE iam.extra;"
    assert i.accept_sql.startswith("CREATE TABLE iam.extra (")
    assert "ADD CONSTRAINT extra_member_id_fkey FOREIGN KEY" in i.accept_sql and "CREATE INDEX ix_extra" in i.accept_sql
    assert i.expected_ddl is None


def test_tabela_mudada_vira_alter_coluna_a_coluna():
    i = items()["iam.member"]
    revert = i.revert_sql.splitlines()
    assert "ALTER TABLE iam.member DROP COLUMN phone;" in revert
    assert "ALTER TABLE iam.member ALTER COLUMN name SET DEFAULT 'x'::text;" in revert
    assert ("ALTER TABLE iam.member ALTER COLUMN email TYPE character varying(255) "
            "USING email::character varying(255);") in revert
    assert "DROP INDEX iam.ix_member_email;" in revert
    assert "CREATE TRIGGER trg_up BEFORE UPDATE ON iam.member" in i.revert_sql
    assert "ALTER TABLE iam.member ADD COLUMN phone character varying(20);" in i.accept_sql
    assert "DROP TRIGGER trg_up ON iam.member;" in i.accept_sql


def test_indice_que_sumiu_e_funcao_e_view():
    got = items()
    assert got["iam.member_login"].revert_sql.startswith("CREATE INDEX ix_login_member ON iam.member_login")
    assert got["iam.member_login"].accept_sql == "DROP INDEX iam.ix_login_member;"
    assert got["iam.soma(integer, integer)"].revert_sql == "DROP FUNCTION iam.soma(integer, integer);"
    view = got["iam.v_members"].revert_sql
    assert view.startswith("DROP VIEW iam.v_members;") and "CREATE VIEW iam.v_members AS" in view


def test_objeto_desconhecido_deixa_o_sql_para_o_dba():
    extra = ("\n--\n-- Name: coisa; Type: OPERATOR CLASS; Schema: iam; Owner: -\n--\n\nCREATE OPERATOR CLASS iam.coisa;\n")
    [i] = [x for x in drift.compare(EXPECTED + extra, EXPECTED) if x.object_key == "iam.coisa"]
    assert i.kind == "extra" and i.revert_sql is None and i.accept_sql.startswith("CREATE OPERATOR CLASS")


def test_indice_sai_antes_da_coluna_que_ele_usa():
    """Revert de coluna com índice: o DROP COLUMN já leva o índice, então o DROP INDEX tem que vir antes.
    (photo_index = a foto + CREATE INDEX ix_member_phone ON iam.member(phone).)"""
    photo = (FIX / "photo_index.dump.sql").read_text()
    [i] = [x for x in drift.compare(photo, EXPECTED) if x.object_key == "iam.member"]
    revert = i.revert_sql.splitlines()
    assert revert.index("DROP INDEX iam.ix_member_phone;") < revert.index("ALTER TABLE iam.member DROP COLUMN phone;")
    accept = i.accept_sql.splitlines()
    assert accept.index("ALTER TABLE iam.member ADD COLUMN phone character varying(20);") < next(
        n for n, l in enumerate(accept) if l.startswith("CREATE INDEX ix_member_phone"))


def dump(*blocks):
    """Dump mínimo no formato do pg_dump: (tipo, schema, nome, ddl)."""
    return "".join(f"\n--\n-- Name: {n}; Type: {t}; Schema: {s}; Owner: -\n--\n\n{ddl}\n" for t, s, n, ddl in blocks)


TABLE = """CREATE TABLE cms.content (
    id bigint NOT NULL,
    {col} jsonb,
    status character varying(20),
    CONSTRAINT content_status_check CHECK ({check})
);"""
CHECK_DUMP = "((status)::text = ANY (ARRAY[('a'::character varying)::text, ('b, c'::character varying)::text]))"
CHECK_ORM = "((status)::text = ANY ((ARRAY['a'::character varying, 'b, c'::character varying])::text[]))"


def test_check_com_array_escrito_de_outro_jeito_nao_e_drift():
    """O IN (...) de um CHECK criado pelo ORM e o mesmo CHECK restaurado de um dump: mesma lista, sem drift."""
    photo = dump(("TABLE", "cms", "content", TABLE.format(col="content", check=CHECK_ORM)))
    expected = dump(("TABLE", "cms", "content", TABLE.format(col="content", check=CHECK_DUMP)))
    assert drift.compare(photo, expected) == []
    assert drift.equivalent_form(CHECK_ORM) == CHECK_DUMP


def test_coluna_renomeada_vira_rename_e_check_mudado_vira_drop_add():
    photo = dump(("TABLE", "cms", "content", TABLE.format(col="conteudo", check="((status)::text <> ''::text)")))
    expected = dump(("TABLE", "cms", "content", TABLE.format(col="content", check=CHECK_DUMP)))
    [i] = drift.compare(photo, expected)
    assert i.kind == "changed"
    assert i.revert_sql.splitlines()[::2] == [
        "ALTER TABLE cms.content DROP CONSTRAINT content_status_check;",
        "ALTER TABLE cms.content RENAME COLUMN conteudo TO content;",
        f"ALTER TABLE cms.content ADD CONSTRAINT content_status_check CHECK ({CHECK_DUMP});"]
    assert "RENAME COLUMN content TO conteudo;" in i.accept_sql and "DROP COLUMN" not in i.accept_sql


def test_coluna_nova_no_fim_nao_e_rename():
    photo = dump(("TABLE", "iam", "t", "CREATE TABLE iam.t (\n    id bigint,\n    a text,\n    b text\n);"))
    expected = dump(("TABLE", "iam", "t", "CREATE TABLE iam.t (\n    id bigint,\n    a text\n);"))
    [i] = drift.compare(photo, expected)
    assert i.revert_sql == "ALTER TABLE iam.t DROP COLUMN b;"


def pessoa(col):
    return dump(
        ("TABLE", "public", "base_pessoa", f"CREATE TABLE public.base_pessoa (\n    {col} integer NOT NULL,\n    nome text\n);"),
        ("DEFAULT", "public", f"base_pessoa {col}",
         f"ALTER TABLE ONLY public.base_pessoa ALTER COLUMN {col} SET DEFAULT nextval('public.seq'::regclass);"),
        ("CONSTRAINT", "public", "base_pessoa pk_pessoa",
         f"ALTER TABLE ONLY public.base_pessoa\n    ADD CONSTRAINT pk_pessoa PRIMARY KEY ({col});"),
        ("INDEX", "public", "ix_pessoa_nome", f"CREATE INDEX ix_pessoa_nome ON public.base_pessoa USING btree (nome, {col});"),
        ("TABLE", "iam", "person", "CREATE TABLE iam.person (\n    id integer,\n    pessoa_id integer\n);"),
        ("FK CONSTRAINT", "iam", "person fk_person_pessoa",
         f"ALTER TABLE ONLY iam.person\n    ADD CONSTRAINT fk_person_pessoa FOREIGN KEY (pessoa_id) REFERENCES public.base_pessoa({col});"),
        ("TABLE", "fin", "charge", "CREATE TABLE fin.charge (\n    id integer,\n    pessoa_id integer\n);"),
        ("FK CONSTRAINT", "fin", "charge fk_charge_pessoa",
         f"ALTER TABLE ONLY fin.charge\n    ADD CONSTRAINT fk_charge_pessoa FOREIGN KEY (pessoa_id) REFERENCES public.base_pessoa({col});"),
    )


def test_rename_vira_um_item_so_com_o_efeito_cascata():
    """Renomear a PK de base_pessoa: o Postgres atualiza a PK, o índice, o default e as FKs das outras tabelas.
    Um item só (a renomeação), com o resto como cascata; o SQL é só o RENAME, nos dois sentidos."""
    photo = pessoa("base_pessoa_id") + dump(("INDEX", "fin", "ix_charge_extra", "CREATE INDEX ix_charge_extra ON fin.charge USING btree (id);"))
    items = drift.compare(photo, pessoa("idpessoa"))
    got = {i.object_key: i for i in items}
    assert set(got) == {"public.base_pessoa", "fin.charge"}                 # fin.charge: tem um índice a mais
    i = got["public.base_pessoa"]
    assert i.revert_sql == "ALTER TABLE public.base_pessoa RENAME COLUMN base_pessoa_id TO idpessoa;"
    assert i.accept_sql == "ALTER TABLE public.base_pessoa RENAME COLUMN idpessoa TO base_pessoa_id;"
    assert i.renamed == ["idpessoa → base_pessoa_id"]
    assert i.cascade == ["default base_pessoa idpessoa", "constraint base_pessoa pk_pessoa", "index ix_pessoa_nome",
                         "table fin.charge", "table iam.person"]
    # fin.charge continua como item, mas só com o que ela tem de próprio (o índice), sem mexer na FK
    assert got["fin.charge"].revert_sql == "DROP INDEX fin.ix_charge_extra;"


def contrato_expected():
    return dump(
        ("TABLE", "public", "gs_contrato", "CREATE TABLE public.gs_contrato (\n    idcontrato integer NOT NULL,\n    valor numeric\n);"),
        ("CONSTRAINT", "public", "gs_contrato pk_contrato",
         "ALTER TABLE ONLY public.gs_contrato\n    ADD CONSTRAINT pk_contrato PRIMARY KEY (idcontrato);"),
        ("VIEW", "public", "v_contratos", "CREATE VIEW public.v_contratos AS\n SELECT idcontrato\n   FROM public.gs_contrato;"),
        ("TABLE", "sub", "feng_contract", "CREATE TABLE sub.feng_contract (\n    id integer,\n    idcontrato integer\n);"),
        ("FK CONSTRAINT", "sub", "feng_contract fk_contract_gs",
         "ALTER TABLE ONLY sub.feng_contract\n    ADD CONSTRAINT fk_contract_gs FOREIGN KEY (idcontrato) REFERENCES public.gs_contrato(idcontrato);"),
        ("TABLE", "fin", "feng_charge", "CREATE TABLE fin.feng_charge (\n    id integer,\n    idcontrato integer\n);"),
        ("FK CONSTRAINT", "fin", "feng_charge fk_charge_gs",
         "ALTER TABLE ONLY fin.feng_charge\n    ADD CONSTRAINT fk_charge_gs FOREIGN KEY (idcontrato) REFERENCES public.gs_contrato(idcontrato);"),
    )


def test_drop_table_cascade_e_um_item_so_com_o_sql_na_ordem():
    """DROP TABLE gs_contrato CASCADE: some a tabela, a view e as FKs das outras. Um item (a tabela) com a cascata;
    o revert recria a tabela, depois as FKs, depois a view; o aceite tira na ordem inversa."""
    photo = dump(
        ("TABLE", "sub", "feng_contract", "CREATE TABLE sub.feng_contract (\n    id integer,\n    idcontrato integer\n);"),
        ("TABLE", "fin", "feng_charge", "CREATE TABLE fin.feng_charge (\n    id integer,\n    idcontrato integer,\n    obs text\n);"),
    )
    items = {i.object_key: i for i in drift.compare(photo, contrato_expected())}
    assert set(items) == {"public.gs_contrato", "fin.feng_charge"}      # fin.feng_charge: tem a coluna obs a mais
    i = items["public.gs_contrato"]
    assert (i.kind, i.members) == ("missing", ["public.gs_contrato", "fin.feng_charge", "sub.feng_contract",
                                              "public.v_contratos"])
    assert i.cascade == ["table fin.feng_charge", "table sub.feng_contract", "view public.v_contratos"]
    rev = i.revert_sql
    order = [rev.index(x) for x in ("CREATE TABLE public.gs_contrato", "ADD CONSTRAINT pk_contrato",
                                    "ADD CONSTRAINT fk_charge_gs", "ADD CONSTRAINT fk_contract_gs",
                                    "CREATE VIEW public.v_contratos")]
    assert order == sorted(order)
    acc = i.accept_sql
    assert acc.index("DROP VIEW public.v_contratos") < acc.index("DROP CONSTRAINT fk_contract_gs") \
        < acc.index("DROP TABLE public.gs_contrato")
    assert "-- efeito cascata: table sub.feng_contract" in i.expected_ddl
    # a outra tabela fica só com o que é dela
    assert items["fin.feng_charge"].revert_sql == "ALTER TABLE fin.feng_charge DROP COLUMN obs;"


def test_normalize_nao_mexe_no_corpo_da_funcao():
    from app.checker.schema import normalize
    dump = "SET x = 1;\nCREATE FUNCTION f() RETURNS int AS $$\nDECLARE   \n\n\n  v int;  \nBEGIN RETURN 1; END $$;   \n"
    kept = normalize(dump, keep_bodies=True)
    assert "DECLARE   \n\n\n  v int;  \n" in kept and "SET x" not in kept
    assert "DECLARE\n\n  v int;\n" in normalize(dump)            # o checker continua com o jeito antigo


def _item(key, type_, kind, revert):
    return drift.Item(object_key=key, object_type=type_, kind=kind, photo_ddl=None, expected_ddl=None,
                      accept_sql=None, revert_sql=revert)


def test_script_cria_schema_e_renomeia_antes_e_apaga_schema_por_ultimo():
    s = drift.script([
        _item("iam.a", "TABLE", "changed", "ALTER TABLE iam.a DROP COLUMN x;"),
        _item("tmp", "SCHEMA", "extra", "DROP SCHEMA tmp;"),
        _item("novo", "SCHEMA", "missing", "CREATE SCHEMA novo;"),
        _item("iam.b", "TABLE", "renamed", "ALTER TABLE iam.c RENAME TO b;"),
        _item("iam.coisa", "OPERATOR CLASS", "extra", None),
    ])
    order = [line for line in s.sql.splitlines() if line and not line.startswith("--")]
    assert order == ["CREATE SCHEMA novo;", "ALTER TABLE iam.c RENAME TO b;", "ALTER TABLE iam.a DROP COLUMN x;",
                     "DROP SCHEMA tmp;"]
    assert s.unsupported == ["operator class iam.coisa"]


def test_tabela_renomeada_vira_um_rename_so():
    # como o Postgres faz num RENAME: muda a tabela e as referências a ela; sequence, índices e constraints não
    renamed = re.sub(r"iam\.member_login(?![\w$])", "iam.login_member", EXPECTED).replace(
        "Name: member_login;", "Name: login_member;").replace("Name: member_login ", "Name: login_member ")
    got = drift.compare(renamed, EXPECTED)
    assert [(i.kind, i.object_key, i.revert_sql) for i in got] == [
        ("renamed", "iam.member_login", "ALTER TABLE iam.login_member RENAME TO member_login;")]
    assert drift.script(got).sql.endswith("ALTER TABLE iam.login_member RENAME TO member_login;")
