--liquibase formatted sql

-- O escopo genérico (todos os clientes) passa a se chamar whitelabel, a nomenclatura usada na empresa.
-- Só o valor do escopo muda. Arquivos já publicados no repositório de changelogs (changelogs/core/...,
-- labels: core) continuam como estão; num ambiente local, o mais simples é recriar o stack.

--changeset hub:0012-scope-whitelabel
--comment: escopo core -> whitelabel
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
--rollback UPDATE hub.requests SET scope = 'core' WHERE scope = 'whitelabel';
--rollback UPDATE hub.migrations SET scope = 'core' WHERE scope = 'whitelabel';
--rollback DELETE FROM hub.scope_schema WHERE scope = 'whitelabel';
--rollback ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope = 'core' OR scope ~ '^client:[a-z0-9_-]+$');
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope = 'core' OR scope ~ '^client:[a-z0-9_-]+$');
ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_scope;
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_scope;
UPDATE hub.requests SET scope = 'whitelabel' WHERE scope = 'core';
UPDATE hub.migrations SET scope = 'whitelabel' WHERE scope = 'core';
-- O runner relê o estado do escopo com o nome novo.
DELETE FROM hub.scope_schema WHERE scope = 'core';
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_scope CHECK (scope = 'whitelabel' OR scope ~ '^client:[a-z0-9_-]+$');
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_scope CHECK (scope = 'whitelabel' OR scope ~ '^client:[a-z0-9_-]+$');
COMMENT ON COLUMN hub.requests.scope IS 'whitelabel (todos os clientes) ou client:<nome>. A migration gerada copia este valor.';
COMMENT ON TABLE hub.target_databases IS
    'Bancos de destino (cliente x ambiente). client vira o label do Liquibase (whitelabel or client-<client>). '
    'connection_ref é só o nome do secret com a conexão; nunca guardar senha aqui.';
