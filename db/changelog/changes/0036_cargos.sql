--liquibase formatted sql

-- Cargos: o gestor (Gestão → Cargos) decide o que cada cargo pode fazer e cria cargos novos ("dba sênior",
-- "dev deploy"). Todo cargo tem um acesso de base (viewer, dev ou dba), que continua sendo o users.role: é ele que
-- decide a Fila do DBA e reverter versão. Os três de sempre (leitor, dev, dba) viram cargos fixos: dá para mudar
-- as permissões deles, não apagar nem trocar o acesso.
--
-- Dar um cargo a alguém aplica as permissões dele; mudar as permissões de um cargo muda as de todos que o têm
-- (cada campo no histórico, hub.user_permission_changes). O ajuste fino por pessoa continua na tela de Usuários.
-- users.cargo nulo (quem foi inserido sem cargo, como o seed) vale como o cargo fixo do role.

--changeset hub:0036-cargos
--comment: hub.cargos e users.cargo
--rollback ALTER TABLE hub.users DROP COLUMN cargo;
--rollback DROP TABLE hub.cargos;
CREATE TABLE hub.cargos (
    key               text        NOT NULL,
    name              text        NOT NULL,
    base              text        NOT NULL,
    can_create        boolean     NOT NULL DEFAULT false,
    can_approve       boolean     NOT NULL DEFAULT false,
    can_self_approve  boolean     NOT NULL DEFAULT false,
    can_merge         boolean     NOT NULL DEFAULT false,
    can_deploy_dev    boolean     NOT NULL DEFAULT false,
    can_deploy_stg    boolean     NOT NULL DEFAULT false,
    can_deploy_prod   boolean     NOT NULL DEFAULT false,
    builtin           boolean     NOT NULL DEFAULT false,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_cargos PRIMARY KEY (key),
    CONSTRAINT uq_cargos_name UNIQUE (name),
    CONSTRAINT uq_cargos_key_base UNIQUE (key, base),
    CONSTRAINT ck_cargos_key CHECK (key ~ '^[a-z0-9][a-z0-9_-]{0,39}$'),
    CONSTRAINT ck_cargos_name CHECK (length(btrim(name)) BETWEEN 1 AND 40),
    CONSTRAINT ck_cargos_base CHECK (base IN ('viewer', 'dev', 'dba')),
    CONSTRAINT ck_cargos_viewer_read_only CHECK (
        base <> 'viewer'
        OR NOT (can_create OR can_merge OR can_approve OR can_self_approve OR can_deploy_dev OR can_deploy_stg
                OR can_deploy_prod)),
    CONSTRAINT ck_cargos_approve_only_dba CHECK (NOT can_approve OR base = 'dba'),
    CONSTRAINT ck_cargos_self_approve_needs_approve CHECK (NOT can_self_approve OR can_approve)
);
COMMENT ON TABLE hub.cargos IS 'Cargos da tela Gestão: o pacote de permissões que cada pessoa recebe. viewer, dev e dba são fixos (builtin).';
COMMENT ON COLUMN hub.cargos.base IS 'Acesso de base (vira users.role): viewer só vê; dev pede; dba revisa a fila e reverte versão. Não muda depois de criado.';

INSERT INTO hub.cargos (key, name, base, can_create, can_approve, can_merge, can_deploy_dev, can_deploy_stg,
                        can_deploy_prod, builtin) VALUES
    ('viewer', 'leitor', 'viewer', false, false, false, false, false, false, true),
    ('dev',    'dev',    'dev',    true,  false, false, false, false, false, true),
    ('dba',    'dba',    'dba',    true,  true,  true,  true,  true,  true,  true);

-- O par (cargo, role) aponta para (key, base): o role de quem tem o cargo é sempre o acesso de base dele.
ALTER TABLE hub.users ADD COLUMN cargo text;
UPDATE hub.users SET cargo = role;
ALTER TABLE hub.users ADD CONSTRAINT fk_users_cargo FOREIGN KEY (cargo, role) REFERENCES hub.cargos (key, base);
CREATE INDEX ix_users_cargo ON hub.users (cargo);
COMMENT ON COLUMN hub.users.cargo IS 'Cargo da pessoa (hub.cargos). Nulo vale como o cargo fixo do role.';
GRANT SELECT, INSERT, UPDATE, DELETE ON hub.cargos TO hub_app;
