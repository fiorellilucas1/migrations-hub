--liquibase formatted sql

-- Conta do Jira de cada pessoa (OAuth 2.0 da Atlassian, "3LO"): a busca de demandas e a aba "Suas demandas" usam
-- a conta da própria pessoa, então ela só vê o que já enxerga no Jira. Os tokens ficam cifrados com HUB_SECRETS_KEY.

--changeset hub:0031-jira-accounts
--comment: hub.jira_accounts (conta do Jira de cada pessoa)
--rollback DROP TABLE hub.jira_accounts;
CREATE TABLE hub.jira_accounts (
    user_id        bigint      NOT NULL,
    account_id     text        NOT NULL,
    display_name   text        NOT NULL,
    email          text,
    cloud_id       text        NOT NULL,
    access_token   bytea       NOT NULL,
    refresh_token  bytea       NOT NULL,
    expires_at     timestamptz NOT NULL,
    linked_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_jira_accounts PRIMARY KEY (user_id),
    CONSTRAINT fk_jira_accounts_user_id FOREIGN KEY (user_id) REFERENCES hub.users (id) ON DELETE CASCADE
);
COMMENT ON TABLE hub.jira_accounts IS
    'Conta do Jira vinculada por cada pessoa (Integrações → Jira), por OAuth 2.0 da Atlassian. Os tokens são cifrados '
    '(Fernet, HUB_SECRETS_KEY); o refresh token gira a cada renovação.';
COMMENT ON COLUMN hub.jira_accounts.cloud_id IS 'Id do site do Jira da FENG na Atlassian (chamadas em api.atlassian.com/ex/jira/<cloud_id>).';
COMMENT ON COLUMN hub.jira_accounts.expires_at IS 'Quando o access token vence; um pouco antes disso o hub renova com o refresh token.';
GRANT SELECT, INSERT, UPDATE, DELETE ON hub.jira_accounts TO hub_app;
