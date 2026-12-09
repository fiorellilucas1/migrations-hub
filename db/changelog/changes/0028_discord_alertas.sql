--liquibase formatted sql

-- Alertas no Discord. Cada pessoa vincula a própria conta do Discord (OAuth2, escopo identify) na página Integrações.
-- As mudanças de status gravam um aviso em hub.notifications na mesma transação; o hub-notifier manda a DM para quem
-- pediu e, a cada intervalo, lembra o @database no canal das requisições paradas na Fila do DBA há mais de N horas úteis.

--changeset hub:0028-users-discord
--comment: users.discord_* (conta do Discord vinculada)
--rollback DROP INDEX hub.uq_users_discord_user_id;
--rollback ALTER TABLE hub.users DROP COLUMN discord_user_id, DROP COLUMN discord_username, DROP COLUMN discord_linked_at, DROP COLUMN discord_dm_blocked_warned_at;
ALTER TABLE hub.users
    ADD COLUMN discord_user_id              text,
    ADD COLUMN discord_username             text,
    ADD COLUMN discord_linked_at            timestamptz,
    ADD COLUMN discord_dm_blocked_warned_at timestamptz;
CREATE UNIQUE INDEX uq_users_discord_user_id ON hub.users (discord_user_id) WHERE discord_user_id IS NOT NULL;
COMMENT ON COLUMN hub.users.discord_user_id IS 'ID da conta do Discord vinculada pela própria pessoa (OAuth2). Nulo: sem DM.';
COMMENT ON COLUMN hub.users.discord_username IS 'Nome de usuário do Discord no momento do vínculo, só para mostrar na tela.';
COMMENT ON COLUMN hub.users.discord_dm_blocked_warned_at IS
    'Último aviso no canal de que a DM não chegou (DMs fechadas). No máximo um por dia; o aviso não leva o conteúdo.';

--changeset hub:0028-requests-awaiting-dba-since
--comment: requests.awaiting_dba_since (desde quando está na Fila do DBA)
--rollback ALTER TABLE hub.requests DROP COLUMN awaiting_dba_since;
ALTER TABLE hub.requests ADD COLUMN awaiting_dba_since timestamptz;
UPDATE hub.requests SET awaiting_dba_since = updated_at WHERE status = 'awaiting_dba';
COMMENT ON COLUMN hub.requests.awaiting_dba_since IS
    'Quando a requisição entrou em awaiting_dba pela última vez (o runner grava). Base do lembrete do @database.';

--changeset hub:0028-notifications
--comment: hub.notifications (avisos a mandar no Discord)
--rollback DROP TABLE hub.notifications;
CREATE TABLE hub.notifications (
    id                 bigint      GENERATED ALWAYS AS IDENTITY,
    event              text        NOT NULL,
    request_id         bigint,
    recipient_user_id  bigint      NOT NULL,
    payload            jsonb       NOT NULL DEFAULT '{}',
    status             text        NOT NULL DEFAULT 'pending',
    attempts           integer     NOT NULL DEFAULT 0,
    next_attempt_at    timestamptz NOT NULL DEFAULT now(),
    last_error         text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    sent_at            timestamptz,
    CONSTRAINT pk_notifications PRIMARY KEY (id),
    CONSTRAINT fk_notifications_request_id FOREIGN KEY (request_id) REFERENCES hub.requests (id) ON DELETE CASCADE,
    CONSTRAINT fk_notifications_recipient_user_id FOREIGN KEY (recipient_user_id) REFERENCES hub.users (id)
        ON DELETE CASCADE,
    CONSTRAINT ck_notifications_event CHECK (event IN (
        'awaiting_dba', 'rejected_auto', 'approved', 'rejected_dba', 'generation_failed', 'merged')),
    CONSTRAINT ck_notifications_status CHECK (status IN ('pending', 'sent', 'skipped', 'failed'))
);
CREATE INDEX ix_notifications_pending ON hub.notifications (next_attempt_at, id) WHERE status = 'pending';
COMMENT ON TABLE hub.notifications IS
    'DMs a mandar no Discord, gravadas na mesma transação da mudança de status. pending → sent; skipped (sem Discord '
    'vinculado, ou DMs fechadas: aí vai só um aviso sem conteúdo no canal); failed (desistiu depois de várias tentativas).';
COMMENT ON COLUMN hub.notifications.payload IS 'O que a mensagem mostra além da requisição: motivo, quem decidiu, erro.';
GRANT SELECT, INSERT, UPDATE ON hub.notifications TO hub_app;

--changeset hub:0028-dba-queue-reminders
--comment: hub.dba_queue_reminders (último lembrete de cada requisição parada)
--rollback DROP TABLE hub.dba_queue_reminders;
CREATE TABLE hub.dba_queue_reminders (
    request_id   bigint      NOT NULL,
    reminded_at  timestamptz NOT NULL,
    CONSTRAINT pk_dba_queue_reminders PRIMARY KEY (request_id),
    CONSTRAINT fk_dba_queue_reminders_request_id FOREIGN KEY (request_id) REFERENCES hub.requests (id)
        ON DELETE CASCADE
);
COMMENT ON TABLE hub.dba_queue_reminders IS
    'Quando cada requisição apareceu no último lembrete do @database. Ela só volta a aparecer depois de mais N horas úteis.';
GRANT SELECT, INSERT, UPDATE ON hub.dba_queue_reminders TO hub_app;
