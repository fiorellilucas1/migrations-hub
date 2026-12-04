--liquibase formatted sql

-- Escopo por banco: `<cliente>:<ambiente>` (ex.: flamengo:dev), com baseline (v0) e versões próprias, ou
-- `whitelabel:<ambiente>`, que vale para todos os bancos daquele ambiente. O cliente `whitelabel` é reservado.
-- Os dados de antes (escopos whitelabel e client:<nome>) eram de teste: são apagados, sem conversão.

--changeset hub:0019-zera-dados-de-teste
--comment: apaga requisições, versões, deploys, baselines e bancos de destino de teste
--rollback SELECT 1;
DELETE FROM hub.deployments;
DELETE FROM hub.decisions;
DELETE FROM hub.check_runs;
DELETE FROM hub.migrations;
DELETE FROM hub.requests;
DELETE FROM hub.scope_schema;
DELETE FROM hub.baselines;
DELETE FROM hub.target_databases;
ALTER SEQUENCE hub.migration_version_seq RESTART WITH 1;

--changeset hub:0019-escopo-por-banco
--comment: escopo <cliente>:<ambiente> em requests, migrations e baselines; cliente whitelabel reservado
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
--rollback ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_client_not_shared;
--rollback ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope = 'whitelabel' OR scope ~ '^client:[a-z0-9_-]+$');
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope = 'whitelabel' OR scope ~ '^client:[a-z0-9_-]+$');
--rollback ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^(whitelabel|client:[a-z0-9_-]+)$');
ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
-- A baseline é de um banco: o escopo compartilhado não tem baseline própria.
ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope
    CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$' AND scope NOT LIKE 'whitelabel:%');
ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_client_not_shared CHECK (client <> 'whitelabel');
COMMENT ON COLUMN hub.requests.scope IS
    '<cliente>:<ambiente> (um banco) ou whitelabel:<ambiente> (todos os bancos do ambiente).';
