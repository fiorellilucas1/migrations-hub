--liquibase formatted sql

-- Quem disparou o check: nulo quando foi o fluxo automático (publicação do worker),
-- o DBA quando foi pelo "testar agora".

--changeset hub:0006-check-runs-requested-by
--comment: requested_by em check_runs
--rollback ALTER TABLE hub.check_runs DROP COLUMN requested_by;
ALTER TABLE hub.check_runs
    ADD COLUMN requested_by bigint,
    ADD CONSTRAINT fk_check_runs_requested_by FOREIGN KEY (requested_by) REFERENCES hub.users (id);
COMMENT ON COLUMN hub.check_runs.requested_by IS
    'Quem disparou o check pelo "testar agora". Nulo quando foi o fluxo automático.';
