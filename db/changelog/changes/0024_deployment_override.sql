--liquibase formatted sql

-- Promoção entre ambientes: um DBA pode furar a ordem (dev → stg → prod, ondas) com um motivo, gravado no deploy.

--changeset hub:0024-deployment-override
--comment: deployments.override_reason
--rollback ALTER TABLE hub.deployments DROP COLUMN override_reason;
ALTER TABLE hub.deployments ADD COLUMN override_reason text;
COMMENT ON COLUMN hub.deployments.override_reason IS
    'Motivo do DBA para aplicar fora da ordem de promoção (ambiente anterior ou onda anterior ainda sem a versão). '
    'Nulo no deploy normal.';
