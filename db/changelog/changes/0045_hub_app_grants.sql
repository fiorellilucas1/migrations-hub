--liquibase formatted sql

--changeset hub:0045-hub-app-grants
--comment: o que faltava no hub_app para os serviços deixarem de entrar como dono do banco
--rollback REVOKE SELECT, INSERT ON hub.scopes FROM hub_app;
--rollback REVOKE USAGE ON SEQUENCE hub.check_run_batch_seq FROM hub_app;
GRANT SELECT, INSERT ON hub.scopes TO hub_app;
GRANT USAGE ON SEQUENCE hub.check_run_batch_seq TO hub_app;
