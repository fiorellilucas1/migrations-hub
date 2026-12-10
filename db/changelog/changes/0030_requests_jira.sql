--liquibase formatted sql

-- Demanda do Jira vinculada à requisição (opcional, uma só). A chave é a referência; o título é uma cópia do Jira no
-- momento do vínculo, para mostrar sem chamar o Jira. O status sempre vem do Jira ao abrir os detalhes.

--changeset hub:0030-requests-jira
--comment: jira_issue_key e jira_issue_summary em requests
--rollback ALTER TABLE hub.requests DROP COLUMN jira_issue_summary, DROP COLUMN jira_issue_key;
ALTER TABLE hub.requests
    ADD COLUMN jira_issue_key text,
    ADD COLUMN jira_issue_summary text,
    ADD CONSTRAINT ck_requests_jira_key CHECK (jira_issue_key ~ '^[A-Z][A-Z0-9_]+-[0-9]+$'),
    ADD CONSTRAINT ck_requests_jira_pair CHECK ((jira_issue_key IS NULL) = (jira_issue_summary IS NULL));
COMMENT ON COLUMN hub.requests.jira_issue_key IS
    'Chave da demanda do Jira vinculada (ex.: DB-312). Nulo: sem demanda.';
COMMENT ON COLUMN hub.requests.jira_issue_summary IS
    'Título da demanda copiado do Jira no momento do vínculo. Nulo junto com jira_issue_key.';
