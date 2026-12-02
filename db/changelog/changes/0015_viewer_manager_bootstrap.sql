--liquibase formatted sql

-- Login aberto para a org: quem é membro da org do GitHub e ainda não está em hub.users entra como **leitor**
-- (role viewer: vê tudo, não muda nada) e pede permissão a um DBA ou gestor. Gestor é quem pode mudar as
-- permissões dos outros (can_manage_users; a tela fica para o painel admin).
--
-- Usuário inicial (is_bootstrap): um só, com todas as permissões, para configurar o pessoal numa instalação
-- nova. Não tem conta no GitHub (github_id = -1): entra pelo caminho GET /api/v1/auth/bootstrap, que só
-- funciona enquanto ele existir e estiver ativo, e não passa pela checagem da org. Enquanto ele existir, quem
-- conhece o caminho entra como ele: depois de configurar o pessoal, EXCLUA. Como é criado por este changeset,
-- não volta.

--changeset hub:0015-viewer-manager-bootstrap
--comment: role viewer, can_manage_users, is_bootstrap e o usuário inicial
--rollback DELETE FROM hub.users WHERE is_bootstrap;
--rollback DROP INDEX hub.uq_users_one_bootstrap;
--rollback ALTER TABLE hub.users DROP COLUMN is_bootstrap;
--rollback ALTER TABLE hub.users DROP COLUMN can_manage_users;
--rollback UPDATE hub.users SET role = 'dev' WHERE role = 'viewer';
--rollback ALTER TABLE hub.users DROP CONSTRAINT ck_users_role;
--rollback ALTER TABLE hub.users ADD CONSTRAINT ck_users_role CHECK (role IN ('dev', 'dba'));
ALTER TABLE hub.users DROP CONSTRAINT ck_users_role;
ALTER TABLE hub.users ADD CONSTRAINT ck_users_role CHECK (role IN ('viewer', 'dev', 'dba'));
ALTER TABLE hub.users ADD COLUMN can_manage_users boolean NOT NULL DEFAULT false;
ALTER TABLE hub.users ADD COLUMN is_bootstrap boolean NOT NULL DEFAULT false;
CREATE UNIQUE INDEX uq_users_one_bootstrap ON hub.users (is_bootstrap) WHERE is_bootstrap;
COMMENT ON COLUMN hub.users.role IS 'viewer (leitor: só vê), dev (pede migrations) ou dba (revisa, merge, deploy).';
COMMENT ON COLUMN hub.users.can_manage_users IS 'Gestor: pode mudar as permissões dos outros (painel admin).';
COMMENT ON COLUMN hub.users.is_bootstrap IS 'Usuário inicial: sem GitHub, entra por GET /auth/bootstrap enquanto existir. Excluir depois de configurar.';

INSERT INTO hub.users (github_id, github_login, name, role, can_approve, can_impersonate, can_manage_users, is_bootstrap)
VALUES (-1, 'hub-inicial', 'Usuário inicial', 'dba', true, true, true, true)
ON CONFLICT (github_id) DO NOTHING;
