--liquibase formatted sql

-- Status que dizem onde a requisição está (28/11):
--   generating -> awaiting_publish (o arquivo já foi gerado; espera o worker publicar)
--   checking   -> awaiting_checks (check na fila) ou checking (o runner está rodando o check)

--changeset hub:0008-requests-status-awaiting
--comment: status awaiting_publish, awaiting_checks e checking em requests
ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_status;
UPDATE hub.requests SET status = 'awaiting_publish' WHERE status = 'generating';
UPDATE hub.requests r SET status = 'awaiting_checks'
    WHERE r.status = 'checking' AND NOT EXISTS (
        SELECT 1 FROM hub.check_runs c JOIN hub.migrations m ON m.id = c.migration_id
        WHERE m.request_id = r.id AND c.status = 'running');
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_status CHECK (status IN (
    'awaiting_publish', 'generation_failed', 'awaiting_checks', 'checking', 'awaiting_dba',
    'rejected', 'approved', 'merged'));
ALTER TABLE hub.requests ALTER COLUMN status SET DEFAULT 'awaiting_publish';
--rollback ALTER TABLE hub.requests DROP CONSTRAINT ck_requests_status;
--rollback UPDATE hub.requests SET status = 'generating' WHERE status = 'awaiting_publish';
--rollback UPDATE hub.requests SET status = 'checking' WHERE status = 'awaiting_checks';
--rollback ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_status CHECK (status IN ('generating', 'generation_failed', 'checking', 'awaiting_dba', 'rejected', 'approved', 'merged'));
--rollback ALTER TABLE hub.requests ALTER COLUMN status SET DEFAULT 'generating';
