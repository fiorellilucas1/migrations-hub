--liquibase formatted sql

-- O escopo é escolhido na requisição, antes de existir migration.
-- A migration gerada copia o scope da requisição.
-- NOT NULL sem default: no momento desta mudança, nenhum ambiente tem requisições gravadas.

--changeset hub:0002-requests-scope
--comment: scope em requests
--rollback ALTER TABLE hub.requests DROP COLUMN scope;
ALTER TABLE hub.requests
    ADD COLUMN scope text NOT NULL,
    ADD CONSTRAINT ck_requests_scope CHECK (scope = 'core' OR scope ~ '^client:[a-z0-9_-]+$');
COMMENT ON COLUMN hub.requests.scope IS
    'core (todos os clientes) ou client:<nome>. A migration gerada copia este valor.';
