"""Os usuários do check-db. O SQL de uma requisição roda antes de qualquer aprovação, então nunca como superusuário.

- `postgres` (HUB_CHECK_DB_USER): cria e apaga bancos, cuida dos outros dois papéis e restaura schemas.
- `hub_restore`: superusuário sem login. A restauração (v0 e foto do drift) assume este papel, porque event trigger e
  extensão exigem superusuário, e depois a posse de tudo passa para o `hub_check`.
- `hub_check`: usuário comum com que o Liquibase e o SQL de volta do drift entram. Não é dono de nenhum banco, por
  isso não apaga os bancos dos outros checks.
"""
from __future__ import annotations

import hashlib

import psycopg
from psycopg import Connection, sql

SQL_USER = "hub_check"
RESTORE_ROLE = "hub_restore"

# Antes do REASSIGN: objetos cujo dono o Postgres exige que seja superusuário ficam com o postgres.
_HAND_OVER = f"""
DO $hub$
DECLARE o record;
BEGIN
    FOR o IN
        SELECT 'EVENT TRIGGER' AS kind, evtname AS name FROM pg_event_trigger
         WHERE evtowner = '{RESTORE_ROLE}'::regrole
        UNION ALL
        SELECT 'FOREIGN DATA WRAPPER', fdwname FROM pg_foreign_data_wrapper WHERE fdwowner = '{RESTORE_ROLE}'::regrole
        UNION ALL
        SELECT 'PUBLICATION', pubname FROM pg_publication WHERE pubowner = '{RESTORE_ROLE}'::regrole
    LOOP
        EXECUTE format('ALTER %s %I OWNER TO CURRENT_USER', o.kind, o.name);
    END LOOP;
END $hub$;
REASSIGN OWNED BY {RESTORE_ROLE} TO {SQL_USER};
GRANT USAGE, CREATE ON SCHEMA public TO {SQL_USER};
"""


def sql_password(admin_password: str) -> str:
    """A senha do `hub_check` sai da senha do `postgres`, para não haver mais uma no .env. O caminho inverso não dá."""
    return hashlib.sha256(f"{SQL_USER}:{admin_password}".encode()).hexdigest()


def ensure_roles(admin: Connection, password: str) -> None:
    """Cria os dois papéis se faltam e repõe a senha e os ajustes do `hub_check` (um SQL em teste pode mudar os dele)."""
    with admin.transaction():
        admin.execute("SELECT pg_advisory_xact_lock(hashtext('hub_check_roles'))")   # runner e deployer juntos
        have = {r[0] for r in admin.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s)",
                                            ([SQL_USER, RESTORE_ROLE],)).fetchall()}
        if RESTORE_ROLE not in have:
            admin.execute(sql.SQL("CREATE ROLE {} SUPERUSER NOLOGIN").format(sql.Identifier(RESTORE_ROLE)))
        if SQL_USER not in have:
            admin.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(SQL_USER)))
        admin.execute(sql.SQL("ALTER ROLE {} RESET ALL").format(sql.Identifier(SQL_USER)))
        admin.execute(sql.SQL("ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD {}").format(
            sql.Identifier(SQL_USER), sql.Literal(password)))


def create_database(admin: Connection, name: str, password: str, template: str | None = None) -> None:
    """Cria o banco (dono: `postgres`) e deixa o `hub_check` criar schemas nele."""
    ensure_roles(admin, password)
    query = sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
    if template:
        query += sql.SQL(" TEMPLATE {}").format(sql.Identifier(template))
    admin.execute(query)
    admin.execute(sql.SQL("GRANT CREATE, TEMPORARY ON DATABASE {} TO {}").format(
        sql.Identifier(name), sql.Identifier(SQL_USER)))


def hand_over(*, host: str, port: int, user: str, password: str, database: str) -> None:
    """Depois de restaurar como `hub_restore`: passa a posse de tudo para o `hub_check`."""
    with psycopg.connect(host=host, port=port, user=user, password=password, dbname=database,
                         autocommit=True) as conn:
        conn.execute(_HAND_OVER)
