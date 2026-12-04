--liquibase formatted sql

-- Multi escopo: o ambiente fica opcional (`flamengo` = o flamengo em todos os ambientes; `whitelabel` = todos os
-- bancos). O whitelabel passa a ser também um cliente, com bancos (e v0) próprios.

--changeset hub:0023-scope-any-environment
--comment: escopo <nome> ou <nome>:<ambiente>; whitelabel pode ser cliente
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
--rollback ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
--rollback ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
--rollback ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$' AND scope NOT LIKE 'whitelabel:%');
--rollback ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_client_not_shared CHECK (client <> 'whitelabel');
ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
ALTER TABLE hub.baselines DROP CONSTRAINT ck_baselines_scope;
ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_client_not_shared;
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope ~ '^[a-z0-9_-]+(:(dev|stg|prod))?$');
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope ~ '^[a-z0-9_-]+(:(dev|stg|prod))?$');
-- A baseline é de um banco (cliente:ambiente), inclusive dos bancos do whitelabel.
ALTER TABLE hub.baselines ADD CONSTRAINT ck_baselines_scope CHECK (scope ~ '^[a-z0-9_-]+:(dev|stg|prod)$');
COMMENT ON COLUMN hub.requests.scope IS
    'Onde a requisição vale: whitelabel (todos os bancos), whitelabel:<ambiente> (todos do ambiente), <cliente> '
    '(o cliente em todos os ambientes) ou <cliente>:<ambiente> (um banco).';
