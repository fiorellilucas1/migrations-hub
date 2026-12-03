--liquibase formatted sql

-- Tela Gestão: o gestor (can_manage_users) dá a cada pessoa o que ela pode fazer no hub. Criar requisição,
-- fazer merge e o deploy (por ambiente) deixam de vir só do papel e viram permissões próprias. O papel
-- continua valendo para a Fila do DBA (revisar, aprovar, testar de novo e reverter versão) e serve de ponto
-- de partida: trocar o papel na tela aplica as permissões padrão dele.
--
-- O preenchimento mantém o que cada um já podia: dev cria; dba cria, faz merge e deploy em todo ambiente.
--
-- Regras no banco: leitor (viewer) não tem nenhuma permissão de escrita; aprovar continua só de DBA
-- (ck_users_can_approve_only_dba, de 0001).
--
-- Toda mudança feita pela tela fica em hub.user_permission_changes (quem mudou, o quê, de/para e quando).

--changeset hub:0016-users-granular-permissions
--comment: can_create, can_merge, can_deploy_dev/stg/prod e o histórico de mudanças de permissão
--rollback DROP TABLE hub.user_permission_changes;
--rollback ALTER TABLE hub.users DROP CONSTRAINT ck_users_viewer_read_only;
--rollback ALTER TABLE hub.users DROP COLUMN can_deploy_prod;
--rollback ALTER TABLE hub.users DROP COLUMN can_deploy_stg;
--rollback ALTER TABLE hub.users DROP COLUMN can_deploy_dev;
--rollback ALTER TABLE hub.users DROP COLUMN can_merge;
--rollback ALTER TABLE hub.users DROP COLUMN can_create;
ALTER TABLE hub.users ADD COLUMN can_create boolean NOT NULL DEFAULT false;
ALTER TABLE hub.users ADD COLUMN can_merge boolean NOT NULL DEFAULT false;
ALTER TABLE hub.users ADD COLUMN can_deploy_dev boolean NOT NULL DEFAULT false;
ALTER TABLE hub.users ADD COLUMN can_deploy_stg boolean NOT NULL DEFAULT false;
ALTER TABLE hub.users ADD COLUMN can_deploy_prod boolean NOT NULL DEFAULT false;

UPDATE hub.users SET can_create = true WHERE role IN ('dev', 'dba');
UPDATE hub.users SET can_merge = true, can_deploy_dev = true, can_deploy_stg = true, can_deploy_prod = true
WHERE role = 'dba';

ALTER TABLE hub.users ADD CONSTRAINT ck_users_viewer_read_only CHECK (
    role <> 'viewer'
    OR NOT (can_create OR can_merge OR can_approve OR can_deploy_dev OR can_deploy_stg OR can_deploy_prod)
);

COMMENT ON COLUMN hub.users.can_create IS 'Pode criar e corrigir requisições.';
COMMENT ON COLUMN hub.users.can_merge IS 'Pode fazer o merge de uma requisição aprovada (dá o número da versão).';
COMMENT ON COLUMN hub.users.can_deploy_dev IS 'Pode fazer deploy e rollback nos bancos de dev.';
COMMENT ON COLUMN hub.users.can_deploy_stg IS 'Pode fazer deploy e rollback nos bancos de stg.';
COMMENT ON COLUMN hub.users.can_deploy_prod IS 'Pode fazer deploy e rollback nos bancos de prod.';

CREATE TABLE hub.user_permission_changes (
    id          bigint      GENERATED ALWAYS AS IDENTITY,
    user_id     bigint      NOT NULL,
    changed_by  bigint      NOT NULL,
    field       text        NOT NULL,
    old_value   text        NOT NULL,
    new_value   text        NOT NULL,
    changed_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_user_permission_changes PRIMARY KEY (id),
    CONSTRAINT fk_user_permission_changes_user FOREIGN KEY (user_id) REFERENCES hub.users (id),
    CONSTRAINT fk_user_permission_changes_changed_by FOREIGN KEY (changed_by) REFERENCES hub.users (id)
);
CREATE INDEX ix_user_permission_changes_user ON hub.user_permission_changes (user_id, changed_at DESC);
COMMENT ON TABLE hub.user_permission_changes IS 'Histórico das mudanças de papel e permissões feitas na tela Gestão.';
-- Histórico: o hub só acrescenta, nunca muda nem apaga.
GRANT SELECT, INSERT ON hub.user_permission_changes TO hub_app;
