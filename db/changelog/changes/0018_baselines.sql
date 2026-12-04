--liquibase formatted sql

-- Baseline = versão 0 de cada escopo: o schema do banco de referência (dump só de schema, SQL puro), guardado no
-- repositório de changelogs em baselines/<whitelabel|client-nome>.sql, na main. Nunca é aplicada nos bancos de
-- destino; serve de ponto de partida dos bancos de teste (checks) e do estado do schema por escopo.
-- Cada registro ou troca é um commit na main e uma linha aqui (o histórico fica). Vale a linha mais recente do escopo.

--changeset hub:0018-baselines
--comment: hub.baselines
--rollback DROP TABLE hub.baselines;
CREATE TABLE hub.baselines (
    id          bigint      GENERATED ALWAYS AS IDENTITY,
    scope       text        NOT NULL,
    file_path   text        NOT NULL,
    commit_sha  text        NOT NULL,
    sha256      text        NOT NULL,
    size_bytes  bigint      NOT NULL,
    created_by  bigint,
    created_at  timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_baselines PRIMARY KEY (id),
    CONSTRAINT fk_baselines_created_by FOREIGN KEY (created_by) REFERENCES hub.users (id),
    CONSTRAINT ck_baselines_scope CHECK (scope ~ '^(whitelabel|client:[a-z0-9_-]+)$')
);
CREATE INDEX ix_baselines_scope ON hub.baselines (scope, id DESC);
COMMENT ON TABLE hub.baselines IS
    'Baselines (versão 0) por escopo: arquivo e commit na main do repositório de changelogs. Vale a mais recente.';
COMMENT ON COLUMN hub.baselines.created_by IS 'Quem registrou. Nulo quando veio do script (scripts/set-baseline.sh).';
GRANT SELECT, INSERT ON hub.baselines TO hub_app;
