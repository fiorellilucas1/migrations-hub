--liquibase formatted sql

-- Deploy até a versão N (Backend 4c): um deployment por versão, e o deploy para na primeira falha.
-- As versões seguintes da mesma chamada não rodam: ficam 'canceled', não 'failed'.

--changeset hub:0009-deployments-canceled
--comment: status canceled em deployments
ALTER TABLE hub.deployments DROP CONSTRAINT ck_deployments_status;
ALTER TABLE hub.deployments ADD CONSTRAINT ck_deployments_status
    CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'canceled'));
COMMENT ON TABLE hub.deployments IS
    'Uma linha por migration x banco x tentativa. Registra quem rodou (o Liquibase não guarda). '
    'liquibase_deployment_id liga o deploy às linhas da databasechangelog do banco. '
    'canceled: não rodou porque uma versão menor do mesmo deploy falhou antes.';
--rollback ALTER TABLE hub.deployments DROP CONSTRAINT ck_deployments_status;
--rollback UPDATE hub.deployments SET status = 'failed' WHERE status = 'canceled';
--rollback ALTER TABLE hub.deployments ADD CONSTRAINT ck_deployments_status CHECK (status IN ('queued', 'running', 'succeeded', 'failed'));
--rollback COMMENT ON TABLE hub.deployments IS 'Uma linha por migration x banco x tentativa. Registra quem rodou (o Liquibase não guarda). liquibase_deployment_id liga o deploy às linhas da databasechangelog do banco.';
