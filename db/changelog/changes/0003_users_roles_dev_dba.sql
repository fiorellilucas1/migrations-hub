--liquibase formatted sql

-- Por enquanto só dois papéis: dev e dba. A permissão de aprovar continua em can_approve,
-- que só um dba pode ter. Outros papéis (manager etc.) ficam para depois.

--changeset hub:0003-users-roles-dev-dba
--comment: papéis só dev e dba
--rollback ALTER TABLE hub.users DROP CONSTRAINT ck_users_role;
--rollback ALTER TABLE hub.users ADD CONSTRAINT ck_users_role CHECK (role IN ('dev', 'dba', 'manager'));
ALTER TABLE hub.users DROP CONSTRAINT ck_users_role;
ALTER TABLE hub.users ADD CONSTRAINT ck_users_role CHECK (role IN ('dev', 'dba'));
