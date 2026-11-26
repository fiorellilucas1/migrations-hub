--liquibase formatted sql

-- Motivo da falha de geração, mostrado ao solicitante para ele corrigir a requisição.
-- Preenchido só quando status = 'generation_failed'.

--changeset hub:0004-requests-generation-error
--comment: generation_error em requests
--rollback ALTER TABLE hub.requests DROP COLUMN generation_error;
ALTER TABLE hub.requests ADD COLUMN generation_error text;
COMMENT ON COLUMN hub.requests.generation_error IS
    'Motivo da falha de geração (status generation_failed). Nulo nos outros status.';
