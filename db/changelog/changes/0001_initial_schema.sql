--liquibase formatted sql

-- Hub de migrations: schema inicial do banco do próprio hub.
-- Modelo e decisões: ver README.md. Aplicado pelo serviço hub-migrate (liquibase update).
-- Cada changeset roda numa transação do Liquibase.

--changeset hub:0001-initial-schema
--comment: schema hub, tabelas, sequência e view
--rollback DROP SCHEMA hub CASCADE;
CREATE SCHEMA hub;

-- ---------------------------------------------------------------------------
-- users: login com GitHub e papel no hub
-- ---------------------------------------------------------------------------
CREATE TABLE hub.users (
    id            bigint      GENERATED ALWAYS AS IDENTITY,
    github_id     bigint      NOT NULL,
    github_login  text        NOT NULL,
    name          text,
    role          text        NOT NULL,
    can_approve   boolean     NOT NULL DEFAULT false,
    is_active     boolean     NOT NULL DEFAULT true,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_users PRIMARY KEY (id),
    CONSTRAINT uq_users_github_id UNIQUE (github_id),
    CONSTRAINT ck_users_role CHECK (role IN ('dev', 'dba', 'manager')),
    CONSTRAINT ck_users_can_approve_only_dba CHECK (NOT can_approve OR role = 'dba')
);
COMMENT ON TABLE hub.users IS
    'Usuários do hub. github_id é o id numérico do GitHub (não muda); github_login pode mudar.';

-- ---------------------------------------------------------------------------
-- target_databases: bancos onde as migrations são aplicadas
-- ---------------------------------------------------------------------------
CREATE TABLE hub.target_databases (
    id              bigint      GENERATED ALWAYS AS IDENTITY,
    client          text        NOT NULL,
    environment     text        NOT NULL,
    wave            smallint    NOT NULL DEFAULT 1,
    connection_ref  text        NOT NULL,
    is_active       boolean     NOT NULL DEFAULT true,
    created_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_target_databases PRIMARY KEY (id),
    CONSTRAINT uq_target_databases_client_environment UNIQUE (client, environment),
    CONSTRAINT ck_target_databases_client CHECK (client ~ '^[a-z0-9_-]+$'),
    CONSTRAINT ck_target_databases_environment CHECK (environment IN ('dev', 'stg', 'prod')),
    CONSTRAINT ck_target_databases_wave CHECK (wave >= 1)
);
COMMENT ON TABLE hub.target_databases IS
    'Bancos de destino (cliente x ambiente). client vira o label do Liquibase (core or client-<client>). '
    'connection_ref é só o nome do secret com a conexão; nunca guardar senha aqui.';

-- ---------------------------------------------------------------------------
-- requests: pedido do solicitante
-- ---------------------------------------------------------------------------
CREATE TABLE hub.requests (
    id            bigint      GENERATED ALWAYS AS IDENTITY,
    requester_id  bigint      NOT NULL,
    title         text        NOT NULL,
    mode          text        NOT NULL,
    input         jsonb       NOT NULL,
    status        text        NOT NULL DEFAULT 'generating',
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_requests PRIMARY KEY (id),
    CONSTRAINT fk_requests_requester_id FOREIGN KEY (requester_id) REFERENCES hub.users (id),
    CONSTRAINT ck_requests_title CHECK (btrim(title) <> ''),
    CONSTRAINT ck_requests_mode CHECK (mode IN ('guided', 'sql')),
    CONSTRAINT ck_requests_status CHECK (status IN (
        'generating', 'generation_failed', 'checking', 'awaiting_dba',
        'rejected', 'approved', 'merged'))
);
CREATE INDEX ix_requests_requester_id ON hub.requests (requester_id);
CREATE INDEX ix_requests_status ON hub.requests (status);
COMMENT ON TABLE hub.requests IS
    'Requisições. input guarda os campos do modo guiado ou o SQL colado no modo sql.';

-- ---------------------------------------------------------------------------
-- migrations: liga a requisição ao commit do PR (uma linha por commit)
-- ---------------------------------------------------------------------------
CREATE SEQUENCE hub.migration_version_seq AS integer;
COMMENT ON SEQUENCE hub.migration_version_seq IS
    'Numeração global das migrations, usada no merge: version_number = nextval(...). '
    'Buracos na sequência são normais.';

CREATE TABLE hub.migrations (
    id                bigint      GENERATED ALWAYS AS IDENTITY,
    request_id        bigint      NOT NULL,
    changeset_id      text        NOT NULL,
    file_path         text        NOT NULL,
    scope             text        NOT NULL,
    pr_url            text,
    commit_sha        text        NOT NULL,
    version_number    integer,
    merged_at         timestamptz,
    merge_commit_sha  text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_migrations PRIMARY KEY (id),
    CONSTRAINT fk_migrations_request_id FOREIGN KEY (request_id) REFERENCES hub.requests (id),
    CONSTRAINT uq_migrations_request_id_commit_sha UNIQUE (request_id, commit_sha),
    CONSTRAINT uq_migrations_version_number UNIQUE (version_number),
    CONSTRAINT ck_migrations_scope CHECK (scope = 'core' OR scope ~ '^client:[a-z0-9_-]+$'),
    CONSTRAINT ck_migrations_commit_sha CHECK (commit_sha ~ '^[0-9a-f]{40}$'),
    CONSTRAINT ck_migrations_merge_commit_sha CHECK (merge_commit_sha ~ '^[0-9a-f]{40}$'),
    CONSTRAINT ck_migrations_merge_fields CHECK (
        (version_number IS NULL AND merged_at IS NULL AND merge_commit_sha IS NULL)
        OR (version_number IS NOT NULL AND merged_at IS NOT NULL AND merge_commit_sha IS NOT NULL))
);
-- Só uma migration (um commit) por requisição pode ser mergeada.
CREATE UNIQUE INDEX uq_migrations_one_merged_per_request
    ON hub.migrations (request_id) WHERE version_number IS NOT NULL;
COMMENT ON TABLE hub.migrations IS
    'Uma linha por commit do PR. O SQL e o rollback ficam no changelog, no Git; o registro de aplicação fica '
    'na databasechangelog de cada banco. version_number é dado no merge e vira a tag v<number> no Liquibase.';

-- ---------------------------------------------------------------------------
-- check_runs: execuções do runner (também é a fila)
-- ---------------------------------------------------------------------------
CREATE TABLE hub.check_runs (
    id            bigint      GENERATED ALWAYS AS IDENTITY,
    migration_id  bigint      NOT NULL,
    status        text        NOT NULL DEFAULT 'queued',
    result        jsonb,
    log           text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    started_at    timestamptz,
    finished_at   timestamptz,
    CONSTRAINT pk_check_runs PRIMARY KEY (id),
    CONSTRAINT fk_check_runs_migration_id FOREIGN KEY (migration_id) REFERENCES hub.migrations (id),
    CONSTRAINT ck_check_runs_status CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'error'))
);
CREATE INDEX ix_check_runs_migration_id ON hub.check_runs (migration_id);
-- Fila: SELECT ... WHERE status = 'queued' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1
CREATE INDEX ix_check_runs_queued ON hub.check_runs (created_at) WHERE status = 'queued';
COMMENT ON TABLE hub.check_runs IS
    'Checks de uma migration (lint, dry-run com update-sql, testes, reversibilidade). '
    'result guarda o resultado estruturado, inclusive o SQL do update-sql.';

-- ---------------------------------------------------------------------------
-- decisions: aprovações e reprovações (só insert)
-- ---------------------------------------------------------------------------
CREATE TABLE hub.decisions (
    id            bigint      GENERATED ALWAYS AS IDENTITY,
    migration_id  bigint      NOT NULL,
    decision      text        NOT NULL,
    origin        text        NOT NULL,
    user_id       bigint,
    check_run_id  bigint,
    reason        text        NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_decisions PRIMARY KEY (id),
    CONSTRAINT fk_decisions_migration_id FOREIGN KEY (migration_id) REFERENCES hub.migrations (id),
    CONSTRAINT fk_decisions_user_id FOREIGN KEY (user_id) REFERENCES hub.users (id),
    CONSTRAINT fk_decisions_check_run_id FOREIGN KEY (check_run_id) REFERENCES hub.check_runs (id),
    CONSTRAINT ck_decisions_decision CHECK (decision IN ('approved', 'rejected')),
    CONSTRAINT ck_decisions_origin CHECK (
        (origin = 'dba' AND user_id IS NOT NULL)
        OR (origin = 'automatic' AND check_run_id IS NOT NULL)),
    CONSTRAINT ck_decisions_reason CHECK (btrim(reason) <> '')
);
CREATE INDEX ix_decisions_migration_id ON hub.decisions (migration_id);
COMMENT ON TABLE hub.decisions IS
    'Aprovações e reprovações, sempre com motivo. Só insert (hub_app não tem UPDATE/DELETE). '
    'A decisão aponta para o commit (migration_id): um commit novo não tem decisão e volta para a fila.';

-- ---------------------------------------------------------------------------
-- deployments: aplicar ou desfazer, banco a banco
-- ---------------------------------------------------------------------------
CREATE TABLE hub.deployments (
    id                       bigint      GENERATED ALWAYS AS IDENTITY,
    migration_id             bigint      NOT NULL,
    target_database_id       bigint      NOT NULL,
    kind                     text        NOT NULL,
    status                   text        NOT NULL DEFAULT 'queued',
    executed_by              bigint      NOT NULL,
    liquibase_deployment_id  varchar(10),
    log                      text,
    created_at               timestamptz NOT NULL DEFAULT now(),
    started_at               timestamptz,
    finished_at              timestamptz,
    CONSTRAINT pk_deployments PRIMARY KEY (id),
    CONSTRAINT fk_deployments_migration_id FOREIGN KEY (migration_id) REFERENCES hub.migrations (id),
    CONSTRAINT fk_deployments_target_database_id FOREIGN KEY (target_database_id) REFERENCES hub.target_databases (id),
    CONSTRAINT fk_deployments_executed_by FOREIGN KEY (executed_by) REFERENCES hub.users (id),
    CONSTRAINT ck_deployments_kind CHECK (kind IN ('apply', 'rollback')),
    CONSTRAINT ck_deployments_status CHECK (status IN ('queued', 'running', 'succeeded', 'failed'))
);
CREATE INDEX ix_deployments_target_database_id_migration_id ON hub.deployments (target_database_id, migration_id);
CREATE INDEX ix_deployments_migration_id ON hub.deployments (migration_id);
COMMENT ON TABLE hub.deployments IS
    'Uma linha por migration x banco x tentativa. Registra quem rodou (o Liquibase não guarda). '
    'liquibase_deployment_id liga o deploy às linhas da databasechangelog do banco.';

-- ---------------------------------------------------------------------------
-- applied_migrations: estado calculado de cada banco
-- ---------------------------------------------------------------------------
-- Para cada banco e migration, vale o último deploy que terminou com sucesso.
-- Se ele foi um apply, a migration está aplicada; se foi um rollback, não está.
-- Versão atual de um banco = max(version_number) desta view.
CREATE VIEW hub.applied_migrations AS
SELECT last_ok.target_database_id,
       last_ok.migration_id,
       m.version_number,
       m.scope,
       last_ok.finished_at AS applied_at
FROM (
    SELECT DISTINCT ON (d.target_database_id, d.migration_id)
           d.target_database_id, d.migration_id, d.kind, d.finished_at
    FROM hub.deployments d
    WHERE d.status = 'succeeded'
    ORDER BY d.target_database_id, d.migration_id, d.id DESC
) AS last_ok
JOIN hub.migrations m ON m.id = last_ok.migration_id
WHERE last_ok.kind = 'apply';
COMMENT ON VIEW hub.applied_migrations IS
    'Migrations aplicadas em cada banco, calculadas a partir de deployments.';

-- ---------------------------------------------------------------------------
-- Papel da aplicação
-- ---------------------------------------------------------------------------
-- NOLOGIN: os usuários de login de cada ambiente recebem este papel (GRANT hub_app TO ...).
-- O papel é do cluster, não do banco; por isso o IF NOT EXISTS.
--changeset hub:0002-app-role splitStatements:false
--comment: papel hub_app
--rollback DROP ROLE IF EXISTS hub_app;
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'hub_app') THEN
        CREATE ROLE hub_app NOLOGIN;
    END IF;
END
$$;

--changeset hub:0003-app-grants
--comment: permissões do hub_app (decisions só insert)
--rollback REVOKE ALL ON ALL TABLES IN SCHEMA hub FROM hub_app;
--rollback REVOKE ALL ON ALL SEQUENCES IN SCHEMA hub FROM hub_app;
--rollback REVOKE ALL ON SCHEMA hub FROM hub_app;
GRANT USAGE ON SCHEMA hub TO hub_app;
GRANT SELECT, INSERT, UPDATE ON
    hub.users, hub.target_databases, hub.requests, hub.migrations,
    hub.check_runs, hub.deployments
    TO hub_app;
-- decisions é só insert: sem UPDATE e sem DELETE.
GRANT SELECT, INSERT ON hub.decisions TO hub_app;
GRANT SELECT ON hub.applied_migrations TO hub_app;
GRANT USAGE ON SEQUENCE hub.migration_version_seq TO hub_app;
