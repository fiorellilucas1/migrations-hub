--liquibase formatted sql

-- Escopo simples: `whitelabel` (todos os bancos) ou `<cliente>` (os bancos do cliente). O ambiente não é escopo, só
-- entra no deploy. A v0 é por escopo: o gestor tira uma vez de um banco cadastrado do cliente, e ela fica fixa.
-- Os dados de antes (escopos com ambiente) eram de teste: são apagados.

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
--comment: escopo whitelabel ou <cliente>; v0 fixa por escopo, com o banco de onde veio
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
--rollback ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+(:(dev|stg|prod))?$');
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+(:(dev|stg|prod))?$');
--rollback ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT uq_baselines_scope;
--rollback ALTER TABLE hub.baselines DROP COLUMN source;
ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+$');
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+$');
ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^[a-z0-9_-]+$');
-- A v0 é fixa: uma por escopo. `source` = o banco de onde foi tirada (cliente/ambiente), ou nulo se veio de arquivo.
ALTER TABLE hub.baselines ADD COLUMN source text;
ALTER TABLE hub.baselines ADD CONSTRAINT uq_baselines_scope UNIQUE (scope);
UPDATE hub.target_databases SET baseline_status = NULL, baseline_error = NULL, baseline_requested_at = NULL,
    baseline_at = NULL, baseline_sql = NULL;
COMMENT ON COLUMN hub.requests.scope IS
    'Onde a requisição vale: whitelabel (todos os bancos) ou <cliente> (os bancos do cliente). O ambiente é do deploy.';
COMMENT ON COLUMN hub.baselines.scope IS
    'O escopo da v0: whitelabel ou <cliente>. Uma por escopo, fixa: tirada uma vez de um banco do cliente.';
COMMENT ON COLUMN hub.target_databases.baseline_status IS
    'A v0 do escopo do banco, quando ela é tirada deste banco: pending (pedida), running, captured (o worker registra), ok ou error.';
