--liquibase formatted sql

-- Uma versão por requisição aprovada, numerada na linha do escopo dela: WL 43, flamengo 8. Acabam a versão aberta da
-- demanda, o fechamento e o patch, e a versão deixa de depender do Jira (a demanda fica só na requisição).
-- A versão de um banco é o par WL.X: a última whitelabel e a última do cliente aplicadas nele (42.5).
--
-- O version_number das migrations continua: é a ordem interna de aplicação, única no hub.
--
-- O que já existia é renumerado, não apagado: cada migration mergeada vira uma versão na linha do escopo dela, na ordem
-- em que era aplicada. As que estavam numa versão aberta entram no fim, na ordem da aprovação; o changelog.yaml da main
-- passa a incluí-las na próxima aprovação (o hub o regrava inteiro).

--changeset hub:0043-release-per-scope splitStatements:false
--comment: releases com um número por escopo, uma por migration mergeada
--rollback DROP FUNCTION hub.target_version(bigint);
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT uq_migrations_release;
--rollback CREATE INDEX ix_migrations_release ON hub.migrations (release_id);
--rollback ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_merge_fields;
--rollback ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_merge_fields CHECK ((merged_at IS NULL) = (merge_commit_sha IS NULL) AND (version_number IS NULL OR merged_at IS NOT NULL));
--rollback ALTER TABLE hub.releases DROP CONSTRAINT uq_releases_scope_number, DROP CONSTRAINT ck_releases_number;
--rollback ALTER TABLE hub.releases RENAME COLUMN created_by TO closed_by;
--rollback ALTER TABLE hub.releases RENAME CONSTRAINT fk_releases_created_by TO fk_releases_closed_by;
--rollback ALTER TABLE hub.releases ADD COLUMN jira_key text, ADD COLUMN jira_summary text, ADD COLUMN status text NOT NULL DEFAULT 'open', ADD COLUMN major int, ADD COLUMN minor int, ADD COLUMN patch int NOT NULL DEFAULT 0, ADD COLUMN parent_id bigint, ADD COLUMN closed_at timestamptz, ADD COLUMN close_requested_by bigint, ADD COLUMN close_error text, ADD COLUMN checked_main bigint;
--rollback UPDATE hub.releases r SET status = 'closed', major = 1, minor = x.n, closed_at = r.created_at FROM (SELECT m.release_id, row_number() OVER (ORDER BY m.version_number) AS n FROM hub.migrations m WHERE m.release_id IS NOT NULL) x WHERE x.release_id = r.id;
--rollback ALTER TABLE hub.releases DROP COLUMN number;
--rollback ALTER TABLE hub.releases ADD CONSTRAINT fk_releases_parent FOREIGN KEY (parent_id) REFERENCES hub.releases (id), ADD CONSTRAINT fk_releases_close_requested_by FOREIGN KEY (close_requested_by) REFERENCES hub.users (id), ADD CONSTRAINT ck_releases_status CHECK (status IN ('open', 'closing', 'closed')), ADD CONSTRAINT ck_releases_number CHECK ((status = 'closed') = (minor IS NOT NULL AND major IS NOT NULL)), ADD CONSTRAINT ck_releases_patch CHECK ((patch = 0) = (parent_id IS NULL)), ADD CONSTRAINT ck_releases_jira_key CHECK (jira_key ~ '^[A-Z][A-Z0-9_]+-[0-9]+$'), ADD CONSTRAINT ck_releases_closing CHECK (status <> 'closing' OR close_requested_by IS NOT NULL);
--rollback CREATE UNIQUE INDEX uq_releases_open ON hub.releases (jira_key, scope) WHERE status <> 'closed' AND jira_key IS NOT NULL;
--rollback CREATE UNIQUE INDEX uq_releases_number ON hub.releases (major, minor, patch) WHERE minor IS NOT NULL;
--rollback CREATE OR REPLACE FUNCTION hub.release_label(p_release_id bigint) RETURNS text LANGUAGE sql STABLE AS $$ SELECT r.major || '.' || r.minor || CASE WHEN r.patch > 0 THEN '.' || r.patch ELSE '' END FROM hub.releases r WHERE r.id = p_release_id AND r.minor IS NOT NULL $$;
ALTER TABLE hub.releases ADD COLUMN number int, ADD COLUMN migration_id bigint;

-- As aprovadas em versão ainda aberta ganham a ordem de aplicação agora.
UPDATE hub.migrations m SET version_number = x.n
  FROM (SELECT o.id, nextval('hub.migration_version_seq') AS n
          FROM (SELECT id FROM hub.migrations WHERE merged_at IS NOT NULL AND version_number IS NULL
                 ORDER BY merged_at, id) o) x
 WHERE x.id = m.id;

INSERT INTO hub.releases (scope, number, created_at, closed_by, migration_id)
SELECT m.scope, row_number() OVER (PARTITION BY m.scope ORDER BY m.version_number), m.merged_at,
       (SELECT d.user_id FROM hub.decisions d
         WHERE d.migration_id = m.id AND d.origin = 'dba' AND d.decision = 'approved' ORDER BY d.id DESC LIMIT 1), m.id
  FROM hub.migrations m WHERE m.version_number IS NOT NULL;

-- A reversão de uma versão de uma requisição só aponta a versão nova dela. A de várias não tem um par único: fica sem
-- ligação (o título e o SQL dela continuam dizendo o que desfaz).
UPDATE hub.requests r SET reverts_release_id = (
    SELECT max(n.id) FROM hub.migrations m JOIN hub.releases n ON n.migration_id = m.id
     WHERE m.release_id = r.reverts_release_id HAVING count(*) = 1)
 WHERE r.reverts_release_id IS NOT NULL;
UPDATE hub.migrations m SET release_id = n.id FROM hub.releases n WHERE n.migration_id = m.id;
DELETE FROM hub.releases WHERE number IS NULL;

-- Sai com as colunas o que dependia delas: índices uq_releases_open e uq_releases_number e as constraints.
ALTER TABLE hub.releases
    DROP COLUMN migration_id, DROP COLUMN jira_key, DROP COLUMN jira_summary, DROP COLUMN status, DROP COLUMN major,
    DROP COLUMN minor, DROP COLUMN patch, DROP COLUMN parent_id, DROP COLUMN closed_at, DROP COLUMN close_requested_by,
    DROP COLUMN close_error, DROP COLUMN checked_main;
ALTER TABLE hub.releases RENAME COLUMN closed_by TO created_by;
ALTER TABLE hub.releases RENAME CONSTRAINT fk_releases_closed_by TO fk_releases_created_by;
ALTER TABLE hub.releases ALTER COLUMN number SET NOT NULL,
    ADD CONSTRAINT ck_releases_number CHECK (number > 0),
    ADD CONSTRAINT uq_releases_scope_number UNIQUE (scope, number);

DROP INDEX hub.ix_migrations_release;
ALTER TABLE hub.migrations ADD CONSTRAINT uq_migrations_release UNIQUE (release_id);
ALTER TABLE hub.migrations DROP CONSTRAINT ck_migrations_merge_fields;
ALTER TABLE hub.migrations ADD CONSTRAINT ck_migrations_merge_fields CHECK (
    (merged_at IS NULL) = (merge_commit_sha IS NULL) AND (merged_at IS NULL) = (version_number IS NULL));

COMMENT ON TABLE hub.releases IS
    'Versões: uma por requisição aprovada, numerada na linha do escopo (WL 43, flamengo 8).';
COMMENT ON COLUMN hub.releases.number IS 'Posição na linha do escopo. Só se compara dentro do mesmo escopo.';
COMMENT ON COLUMN hub.releases.created_by IS 'Quem aprovou a requisição.';
COMMENT ON COLUMN hub.migrations.release_id IS 'Versão da requisição, dada na aprovação junto com o version_number.';
COMMENT ON COLUMN hub.requests.reverts_release_id IS
    'Versão que esta requisição desfaz (Reverter… no banco). Aprovada, vira a próxima versão da mesma linha.';

CREATE OR REPLACE FUNCTION hub.release_label(p_release_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN r.scope = 'whitelabel' THEN 'WL' ELSE r.scope END || ' ' || r.number
    FROM hub.releases r WHERE r.id = p_release_id
$$;
COMMENT ON FUNCTION hub.release_label(bigint) IS 'Rótulo da versão: WL 43 ou flamengo 8.';

CREATE FUNCTION hub.target_version(p_target_database_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT coalesce(max(r.number) FILTER (WHERE r.scope = 'whitelabel'), 0) || '.' ||
           coalesce(max(r.number) FILTER (WHERE r.scope <> 'whitelabel'), 0)
    FROM hub.applied_migrations a
    JOIN hub.migrations m ON m.id = a.migration_id
    JOIN hub.releases r ON r.id = m.release_id
    WHERE a.target_database_id = p_target_database_id
    HAVING count(*) > 0
$$;
COMMENT ON FUNCTION hub.target_version(bigint) IS
    'Versão do banco, o par WL.X: a última whitelabel e a última do cliente aplicadas (42.5). Nulo: nada aplicado.';
GRANT EXECUTE ON FUNCTION hub.target_version(bigint) TO hub_app;

-- A main de alguns escopos cresceu com as que estavam em versão aberta: testa de novo quem estava na Fila do DBA com
-- um check sobre a main antiga (sem isto, ficaria desatualizada até alguém rodar os checks à mão).
--changeset hub:0043-recheck-outdated
--comment: novo check para as requisições em andamento testadas sobre a main de antes
--rollback empty
INSERT INTO hub.check_runs (migration_id, scope, batch)
SELECT m.id, m.scope, nextval('hub.check_run_batch_seq')
  FROM hub.requests r
  JOIN LATERAL (SELECT id, scope FROM hub.migrations WHERE request_id = r.id ORDER BY id DESC LIMIT 1) m ON true
  JOIN LATERAL (SELECT c.result FROM hub.check_runs c WHERE c.migration_id = m.id AND c.result IS NOT NULL
                 ORDER BY c.id DESC LIMIT 1) last ON true
 WHERE r.status IN ('awaiting_dba', 'approved')
   AND NOT EXISTS (SELECT 1 FROM hub.check_runs c WHERE c.migration_id = m.id AND c.status IN ('queued', 'running'))
   AND (last.result->'base'->>'main')::bigint IS DISTINCT FROM
       (SELECT coalesce(max(v.version_number), 0) FROM hub.migrations v WHERE v.scope IN ('whitelabel', m.scope));
