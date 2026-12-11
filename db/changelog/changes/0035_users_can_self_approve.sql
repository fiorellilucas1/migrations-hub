--liquibase formatted sql

-- Auto-aprovação: por padrão quem pediu não aprova a própria requisição (precisa de outro DBA). O gestor pode dar a
-- um DBA que aprova (can_approve) a permissão de aprovar as próprias requisições também. Nenhum papel ganha por padrão.

--changeset hub:0035-users-can-self-approve
--comment: can_self_approve (aprovar a própria requisição)
--rollback ALTER TABLE hub.users DROP CONSTRAINT ck_users_self_approve_needs_approve;
--rollback ALTER TABLE hub.users DROP COLUMN can_self_approve;
ALTER TABLE hub.users ADD COLUMN can_self_approve boolean NOT NULL DEFAULT false;
ALTER TABLE hub.users ADD CONSTRAINT ck_users_self_approve_needs_approve CHECK (NOT can_self_approve OR can_approve);
COMMENT ON COLUMN hub.users.can_self_approve IS 'Pode aprovar a própria requisição (só com can_approve). Sem ela, outro DBA aprova.';
