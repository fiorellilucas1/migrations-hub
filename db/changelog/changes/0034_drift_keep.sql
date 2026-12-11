--liquibase formatted sql

-- "Manter no banco": o drift vira uma requisição normal (versão para todos os bancos do escopo). No banco de onde
-- ele veio, a mudança já está: o deploy só registra o changeset (changelog-sync), sem rodar o SQL.

--changeset hub:0034-requests-keeps-drift
--comment: requests.keeps_drift_target_id e keeps_drift_check_id
--rollback ALTER TABLE hub.requests DROP COLUMN keeps_drift_check_id, DROP COLUMN keeps_drift_target_id;
ALTER TABLE hub.requests
    ADD COLUMN keeps_drift_target_id bigint,
    ADD COLUMN keeps_drift_check_id bigint,
    ADD CONSTRAINT fk_requests_keeps_drift_target FOREIGN KEY (keeps_drift_target_id) REFERENCES hub.target_databases (id),
    ADD CONSTRAINT fk_requests_keeps_drift_check FOREIGN KEY (keeps_drift_check_id) REFERENCES hub.drift_checks (id),
    ADD CONSTRAINT ck_requests_keeps_drift_pair CHECK ((keeps_drift_target_id IS NULL) = (keeps_drift_check_id IS NULL));
CREATE INDEX ix_requests_keeps_drift_target ON hub.requests (keeps_drift_target_id) WHERE keeps_drift_target_id IS NOT NULL;
COMMENT ON COLUMN hub.requests.keeps_drift_target_id IS
    'Banco cujo drift esta requisição oficializa ("Manter no banco"). Nele, o deploy só faz changelog-sync.';
COMMENT ON COLUMN hub.requests.keeps_drift_check_id IS 'Comparação de drift de onde saiu o SQL desta requisição.';
