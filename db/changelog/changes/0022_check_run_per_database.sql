--liquibase formatted sql

-- Um check por banco: numa migration de `whitelabel:<ambiente>`, cada banco ativo do ambiente ganha o próprio check
-- (fila, estado e log). Os checks criados juntos formam uma rodada (`batch`); a decisão sai quando a rodada termina.

--changeset hub:0022-check-run-per-database splitStatements:false
--comment: check_runs.scope e check_runs.batch; check_batch_status(migration)
--rollback DROP FUNCTION hub.check_batch_status(bigint);
--rollback DROP INDEX hub.ix_check_runs_batch;
--rollback ALTER TABLE hub.check_runs DROP COLUMN scope, DROP COLUMN batch;
--rollback DROP SEQUENCE hub.check_run_batch_seq;
CREATE SEQUENCE hub.check_run_batch_seq;
ALTER TABLE hub.check_runs ADD COLUMN scope text, ADD COLUMN batch bigint;
UPDATE hub.check_runs SET batch = id;
SELECT setval('hub.check_run_batch_seq', coalesce((SELECT max(id) FROM hub.check_runs), 0) + 1, false);
ALTER TABLE hub.check_runs ALTER COLUMN batch SET NOT NULL, ALTER COLUMN batch SET DEFAULT nextval('hub.check_run_batch_seq');
CREATE INDEX ix_check_runs_batch ON hub.check_runs (migration_id, batch);
COMMENT ON COLUMN hub.check_runs.scope IS
    'O banco (cliente:ambiente) em que o check roda. Nulo nos checks antigos e quando o ambiente não tem banco ativo.';
COMMENT ON COLUMN hub.check_runs.batch IS
    'A rodada: os checks da migration criados juntos, um por banco (hub.check_run_batch_seq; um check avulso é uma rodada sozinho).';

CREATE FUNCTION hub.check_batch_status(p_migration_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    -- O estado da rodada mais recente da migration: queued, running, failed, error ou succeeded (nulo sem checks).
    SELECT CASE
        WHEN count(*) = 0 THEN NULL
        WHEN bool_and(c.status = 'queued') THEN 'queued'
        WHEN bool_or(c.status IN ('queued', 'running')) THEN 'running'
        WHEN bool_or(c.status = 'failed') THEN 'failed'
        WHEN bool_or(c.status = 'error') THEN 'error'
        ELSE 'succeeded' END
    FROM hub.check_runs c
    WHERE c.migration_id = p_migration_id
      AND c.batch = (SELECT max(batch) FROM hub.check_runs WHERE migration_id = p_migration_id)
$$;
COMMENT ON FUNCTION hub.check_batch_status(bigint) IS
    'Estado da rodada mais recente de checks da migration (um check por banco): rodando enquanto algum roda; '
    'reprovada se algum reprovou; erro se algum deu erro do hub; senão, passou.';
