--liquibase formatted sql

-- Escopos cadastrados: o gestor cadastra o escopo (`whitelabel` ou um cliente) com a v0 dele (o dump, fixo) e os
-- bancos do escopo. O ambiente não é escopo, só entra no deploy. Os dados de antes eram de teste: são apagados.

--changeset hub:0025-zera-dados-de-teste
--comment: apaga requisições, versões, deploys, schemas e baselines de teste (os bancos cadastrados ficam)
--rollback SELECT 1;
DELETE FROM hub.deployments;
DELETE FROM hub.decisions;
DELETE FROM hub.check_runs;
DELETE FROM hub.migrations;
DELETE FROM hub.requests;
DELETE FROM hub.scope_schema;
DELETE FROM hub.baselines;
ALTER SEQUENCE hub.migration_version_seq RESTART WITH 1;

--changeset hub:0025-escopo-whitelabel-ou-cliente
--comment: escopos cadastrados (whitelabel e clientes), uma v0 fixa por escopo; sai a v0 tirada de cada banco
--rollback DROP TABLE hub.scopes;
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT uq_baselines_scope;
--rollback ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+(:(dev|stg|prod))?$');
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+(:(dev|stg|prod))?$');
--rollback ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
--rollback ALTER TABLE hub.target_databases ADD COLUMN baseline_status text, ADD COLUMN baseline_error text, ADD COLUMN baseline_requested_at timestamptz, ADD COLUMN baseline_at timestamptz, ADD COLUMN baseline_sql text;
--rollback ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_baseline_status CHECK (baseline_status IS NULL OR baseline_status IN ('pending', 'running', 'captured', 'ok', 'error'));
ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+$');
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+$');
ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^[a-z0-9_-]+$');
-- A v0 é fixa: uma por escopo.
ALTER TABLE hub.baselines ADD CONSTRAINT uq_baselines_scope UNIQUE (scope);
ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_baseline_status;
ALTER TABLE hub.target_databases DROP COLUMN baseline_status, DROP COLUMN baseline_error,
    DROP COLUMN baseline_requested_at, DROP COLUMN baseline_at, DROP COLUMN baseline_sql;

CREATE TABLE hub.scopes (
    name        text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    created_by  bigint,
    CONSTRAINT pk_scopes PRIMARY KEY (name),
    CONSTRAINT fk_scopes_created_by FOREIGN KEY (created_by) REFERENCES hub.users (id),
    CONSTRAINT ck_scopes_name CHECK (name ~ '^[a-z0-9_-]+$')
);
-- Os clientes que já têm banco cadastrado viram escopos (sem v0: o gestor sobe depois só por terminal).
INSERT INTO hub.scopes (name) SELECT DISTINCT client FROM hub.target_databases;
COMMENT ON TABLE hub.scopes IS
    'Escopos cadastrados pelo gestor: whitelabel (vale para todos os clientes) e um por cliente. Cada um tem uma v0 '
    'fixa (hub.baselines, subida no cadastro do escopo) e os bancos dele (hub.target_databases.client).';
COMMENT ON COLUMN hub.requests.scope IS
    'Onde a requisição vale: whitelabel (todos os clientes) ou o cliente. O ambiente é do deploy.';
COMMENT ON COLUMN hub.baselines.scope IS
    'O escopo da v0. Uma por escopo, fixa: subida no cadastro do escopo.';
COMMENT ON COLUMN hub.target_databases.client IS
    'O escopo do banco (hub.scopes.name): recebe as versões do whitelabel e as dele.';
