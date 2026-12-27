--liquibase formatted sql

-- Ambientes locais: containers Postgres no PC de cada pessoa, no schema do whitelabel ou de um cliente. Quem mexe no
-- Docker é o agente local (agent/), que roda no PC dela e busca os pedidos aqui, como os outros processos do hub fazem
-- com as filas. O hub nunca conecta no PC.

--changeset hub:0046-local-envs
--comment: hub.local_agents, hub.local_envs e a fila hub.local_jobs
--rollback DROP TABLE hub.local_jobs;
--rollback DROP TABLE hub.local_envs;
--rollback DROP TABLE hub.local_agents;
CREATE TABLE hub.local_agents (
    user_id         bigint      NOT NULL,
    token_hash      text        NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    last_seen_at    timestamptz,
    docker_version  text,
    CONSTRAINT pk_local_agents PRIMARY KEY (user_id),
    CONSTRAINT fk_local_agents_user_id FOREIGN KEY (user_id) REFERENCES hub.users (id) ON DELETE CASCADE,
    CONSTRAINT uq_local_agents_token_hash UNIQUE (token_hash)
);
COMMENT ON TABLE hub.local_agents IS
    'O agente local de cada pessoa (um PC por pessoa). Só o hash SHA-256 da chave; gerar outra invalida a anterior.';
COMMENT ON COLUMN hub.local_agents.last_seen_at IS 'Última chamada do agente. Nulo: a chave ainda não foi usada.';

CREATE TABLE hub.local_envs (
    id             bigint      GENERATED ALWAYS AS IDENTITY,
    uid            uuid        NOT NULL DEFAULT gen_random_uuid(),
    user_id        bigint      NOT NULL,
    name           text        NOT NULL,
    scope          text        NOT NULL,
    mirrors        text        NOT NULL,
    migration_ids  bigint[]    NOT NULL,
    applied_count  int         NOT NULL DEFAULT 0,
    port           int,
    ready          boolean     NOT NULL DEFAULT false,
    docker_state   text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_local_envs PRIMARY KEY (id),
    CONSTRAINT fk_local_envs_user_id FOREIGN KEY (user_id) REFERENCES hub.users (id) ON DELETE CASCADE,
    CONSTRAINT uq_local_envs_uid UNIQUE (uid),
    CONSTRAINT uq_local_envs_user_id_name UNIQUE (user_id, name),
    CONSTRAINT ck_local_envs_mirrors CHECK (mirrors IN ('latest', 'dev', 'stg', 'prod')),
    CONSTRAINT ck_local_envs_docker_state CHECK (docker_state IN ('running', 'stopped', 'missing'))
);
COMMENT ON TABLE hub.local_envs IS 'Containers Postgres no PC de cada pessoa, criados pelo agente local dela.';
COMMENT ON COLUMN hub.local_envs.uid IS 'Vai na label do container: é por ela que o agente acha o que é dele.';
COMMENT ON COLUMN hub.local_envs.mirrors IS 'O que o container imita: a última versão ou o que está aplicado num ambiente do cliente.';
COMMENT ON COLUMN hub.local_envs.migration_ids IS 'As versões do container, na ordem de aplicação, fixadas na criação.';
COMMENT ON COLUMN hub.local_envs.applied_count IS 'Quantas de migration_ids já entraram.';
COMMENT ON COLUMN hub.local_envs.ready IS 'A criação terminou. Falso depois de uma falha: dá para tentar de novo ou apagar.';
COMMENT ON COLUMN hub.local_envs.docker_state IS 'Como o agente viu o container pela última vez; missing: sumiu do PC.';

CREATE TABLE hub.local_jobs (
    id           bigint      GENERATED ALWAYS AS IDENTITY,
    env_id       bigint      NOT NULL,
    kind         text        NOT NULL,
    status       text        NOT NULL DEFAULT 'queued',
    steps        jsonb       NOT NULL DEFAULT '[]',
    error        text,
    log          text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    finished_at  timestamptz,
    CONSTRAINT pk_local_jobs PRIMARY KEY (id),
    CONSTRAINT fk_local_jobs_env_id FOREIGN KEY (env_id) REFERENCES hub.local_envs (id) ON DELETE CASCADE,
    CONSTRAINT ck_local_jobs_kind CHECK (kind IN ('create', 'start', 'stop', 'remove')),
    CONSTRAINT ck_local_jobs_status CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'canceled'))
);
CREATE UNIQUE INDEX uq_local_jobs_one_active_per_env ON hub.local_jobs (env_id) WHERE status IN ('queued', 'running');
CREATE INDEX ix_local_jobs_env_id ON hub.local_jobs (env_id);
COMMENT ON TABLE hub.local_jobs IS 'Fila do agente local: criar, iniciar, parar e apagar. Um pedido por container de cada vez.';

GRANT SELECT, INSERT, UPDATE, DELETE ON hub.local_agents, hub.local_envs, hub.local_jobs TO hub_app;

--changeset hub:0046-local-changes
--comment: comparar o container com as versões dele (check) e recriar do zero (recreate)
--rollback DELETE FROM hub.local_jobs WHERE kind IN ('check', 'recreate');
--rollback ALTER TABLE hub.local_jobs DROP CONSTRAINT ck_local_jobs_kind;
--rollback ALTER TABLE hub.local_jobs ADD CONSTRAINT ck_local_jobs_kind CHECK (kind IN ('create', 'start', 'stop', 'remove'));
--rollback ALTER TABLE hub.local_envs DROP COLUMN changes;
ALTER TABLE hub.local_envs ADD COLUMN changes jsonb;
ALTER TABLE hub.local_jobs DROP CONSTRAINT ck_local_jobs_kind;
ALTER TABLE hub.local_jobs ADD CONSTRAINT ck_local_jobs_kind
    CHECK (kind IN ('create', 'recreate', 'start', 'stop', 'remove', 'check'));
COMMENT ON COLUMN hub.local_envs.changes IS
    'O que foi mudado na mão no container, na última comparação: quando, objetos e o SQL de ida e de volta. Nulo: não comparado desde a última mudança de versão.';
