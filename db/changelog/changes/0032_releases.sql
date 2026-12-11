--liquibase formatted sql

-- Versões agrupadas pela demanda do Jira (docs/plano-versao-jira.md). Uma versão junta as requisições de uma demanda
-- (issue ou épico) num escopo. Fica aberta até alguém fechar; no fechamento ganha o número (major.minor) e cada
-- requisição dela ganha o version_number, a ordem de aplicação no changelog.yaml. Um merge depois de fechada vira
-- patch (major.minor.patch), já fechado.

--changeset hub:0032-releases
--comment: tabela releases e migrations.release_id
--rollback ALTER TABLE hub.migrations DROP COLUMN release_id;
--rollback DROP TABLE hub.releases;
CREATE TABLE hub.releases (
    id           bigint GENERATED ALWAYS AS IDENTITY,
    scope        text NOT NULL,
    jira_key     text,
    jira_summary text,
    status       text NOT NULL DEFAULT 'open',
    major        int,
    minor        int,
    patch        int NOT NULL DEFAULT 0,
    parent_id    bigint,
    created_at   timestamptz NOT NULL DEFAULT now(),
    closed_at    timestamptz,
    closed_by    bigint,
    CONSTRAINT pk_releases PRIMARY KEY (id),
    CONSTRAINT fk_releases_parent FOREIGN KEY (parent_id) REFERENCES hub.releases (id),
    CONSTRAINT fk_releases_closed_by FOREIGN KEY (closed_by) REFERENCES hub.users (id),
    CONSTRAINT ck_releases_status CHECK (status IN ('open', 'closing', 'closed')),
    CONSTRAINT ck_releases_number CHECK ((status = 'closed') = (minor IS NOT NULL AND major IS NOT NULL)),
    CONSTRAINT ck_releases_patch CHECK ((patch = 0) = (parent_id IS NULL)),
    CONSTRAINT ck_releases_jira_key CHECK (jira_key ~ '^[A-Z][A-Z0-9_]+-[0-9]+$')
);
CREATE UNIQUE INDEX uq_releases_open ON hub.releases (jira_key, scope)
    WHERE status <> 'closed' AND jira_key IS NOT NULL;
CREATE UNIQUE INDEX uq_releases_number ON hub.releases (major, minor, patch) WHERE minor IS NOT NULL;
COMMENT ON TABLE hub.releases IS
    'Versões: requisições agrupadas pela demanda do Jira e pelo escopo. Abertas até alguém fechar.';
COMMENT ON COLUMN hub.releases.jira_key IS
    'Issue ou épico que agrupa (HUB_RELEASE_GROUP). Nulo: requisição sem demanda, versão fechada no merge.';
COMMENT ON COLUMN hub.releases.patch IS
    '0 na versão; 1, 2… nos ajustes mergeados depois de fechada (parent_id aponta a versão).';

ALTER TABLE hub.migrations ADD COLUMN release_id bigint,
    ADD CONSTRAINT fk_migrations_release FOREIGN KEY (release_id) REFERENCES hub.releases (id);
CREATE INDEX ix_migrations_release ON hub.migrations (release_id);
COMMENT ON COLUMN hub.migrations.release_id IS
    'Versão da requisição, dada no merge. version_number só é preenchido quando a versão fecha.';

GRANT SELECT, INSERT, UPDATE ON hub.releases TO hub_app;

-- Mergeada sem número: a requisição de uma versão aberta. Antes, número, merged_at e commit do merge andavam juntos.
--changeset hub:0032-migrations-merged-without-number
--comment: merged_at e merge_commit_sha juntos; version_number só em mergeada; uma mergeada por requisição
--rollback DROP INDEX hub.uq_migrations_one_merged_per_request;
--rollback CREATE UNIQUE INDEX uq_migrations_one_merged_per_request ON hub.migrations (request_id) WHERE version_number IS NOT NULL;
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_merge_fields;
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_merge_fields CHECK ((version_number IS NULL AND merged_at IS NULL AND merge_commit_sha IS NULL) OR (version_number IS NOT NULL AND merged_at IS NOT NULL AND merge_commit_sha IS NOT NULL));
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_merge_fields;
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_merge_fields CHECK (
    (merged_at IS NULL) = (merge_commit_sha IS NULL) AND (version_number IS NULL OR merged_at IS NOT NULL));
DROP INDEX hub.uq_migrations_one_merged_per_request;
CREATE UNIQUE INDEX uq_migrations_one_merged_per_request ON hub.migrations (request_id) WHERE merged_at IS NOT NULL;
