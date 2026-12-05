--liquibase formatted sql

-- Escopo simples: `whitelabel` (todos os bancos) ou `<cliente>` (os bancos do cliente). O ambiente não é escopo, só
-- entra no deploy. A v0 é por escopo (upload do dump de prod do cliente, ou do whitelabel); sai a v0 tirada
-- automaticamente de cada banco no cadastro. Os dados de antes (escopos com ambiente) eram de teste: são apagados.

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
--comment: escopo whitelabel ou <cliente>; sai a v0 automática por banco
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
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
ALTER TABLE hub.target_databases DROP CONSTRAINT IF EXISTS ck_target_databases_baseline_status;
ALTER TABLE hub.target_databases DROP COLUMN baseline_status, DROP COLUMN baseline_error,
    DROP COLUMN baseline_requested_at, DROP COLUMN baseline_at, DROP COLUMN baseline_sql;
COMMENT ON COLUMN hub.requests.scope IS
    'Onde a requisição vale: whitelabel (todos os bancos) ou <cliente> (os bancos do cliente). O ambiente é do deploy.';
COMMENT ON COLUMN hub.baselines.scope IS
    'O escopo da v0: whitelabel ou <cliente>. A do cliente é o dump de prod dele, para os três ambientes.';
