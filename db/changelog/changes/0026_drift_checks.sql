--liquibase formatted sql

-- Drift: o deployer compara o schema de cada banco com o esperado (v0 do escopo + as versões aplicadas nele) e
-- testa a volta numa cópia descartável. Uma linha por comparação; a tela mostra a última de cada banco.

--changeset hub:0026-drift-checks
--comment: hub.drift_checks
--rollback DROP TABLE hub.drift_checks;
CREATE TABLE hub.drift_checks (
    id                  bigint      GENERATED ALWAYS AS IDENTITY,
    target_database_id  bigint      NOT NULL,
    requested_by        bigint,
    status              text        NOT NULL DEFAULT 'queued',
    color               text,
    expected_versions   integer[],
    items               jsonb,
    script_sql          text,
    reasons             jsonb,
    log                 text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    started_at          timestamptz,
    finished_at         timestamptz,
    CONSTRAINT pk_drift_checks PRIMARY KEY (id),
    CONSTRAINT fk_drift_checks_target_database_id FOREIGN KEY (target_database_id)
        REFERENCES hub.target_databases (id) ON DELETE CASCADE,
    CONSTRAINT fk_drift_checks_requested_by FOREIGN KEY (requested_by) REFERENCES hub.users (id),
    CONSTRAINT ck_drift_checks_status CHECK (status IN ('queued', 'running', 'done', 'error')),
    CONSTRAINT ck_drift_checks_color CHECK (color IS NULL OR color IN ('ok', 'yellow', 'red')),
    CONSTRAINT ck_drift_checks_color_done CHECK ((status = 'done') = (color IS NOT NULL))
);
CREATE INDEX ix_drift_checks_target ON hub.drift_checks (target_database_id, id DESC);
CREATE UNIQUE INDEX uq_drift_checks_pending ON hub.drift_checks (target_database_id)
    WHERE status IN ('queued', 'running');
COMMENT ON TABLE hub.drift_checks IS
    'Comparações de drift por banco. color: ok (sem drift), yellow (a volta testada na cópia deixa o schema igual ao '
    'esperado, sem perder dados), red (não volta igual, ou a volta apaga dados: DBA analisa). requested_by nulo: a '
    'comparação diária automática.';
COMMENT ON COLUMN hub.drift_checks.expected_versions IS 'Versões aplicadas no banco usadas no esperado (sobre a v0).';
COMMENT ON COLUMN hub.drift_checks.items IS 'Diferenças: [{kind, key, status, actual, expected, revert_sql}].';
COMMENT ON COLUMN hub.drift_checks.script_sql IS 'SQL que leva o banco de volta ao esperado (testado na cópia).';
COMMENT ON COLUMN hub.drift_checks.reasons IS 'Por que ficou vermelho (lista de frases). Vazio no amarelo.';
GRANT SELECT, INSERT, UPDATE ON hub.drift_checks TO hub_app;

--changeset hub:0026-drift-checks-skipped
--comment: status skipped (escopo sem v0 registrada: não há esperado para comparar)
--rollback ALTER TABLE hub.drift_checks DROP CONSTRAINT ck_drift_checks_status;
--rollback ALTER TABLE hub.drift_checks ADD CONSTRAINT ck_drift_checks_status CHECK (status IN ('queued', 'running', 'done', 'error'));
ALTER TABLE hub.drift_checks DROP CONSTRAINT ck_drift_checks_status;
ALTER TABLE hub.drift_checks ADD CONSTRAINT ck_drift_checks_status
    CHECK (status IN ('queued', 'running', 'done', 'error', 'skipped'));
COMMENT ON COLUMN hub.drift_checks.status IS
    'queued, running, done (com cor), error (erro do hub) ou skipped (o escopo não tem v0 registrada: não há esperado).';
