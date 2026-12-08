--liquibase formatted sql

-- Correção de drift: quando a comparação dá amarelo (a volta foi testada numa cópia e não perde dados), o deployer
-- abre sozinho uma correção só para aquele banco. Um DBA aprova; o deployer compara de novo e, se o SQL de volta
-- ainda for o mesmo, roda no banco. Não vira versão nem entra no changelog.

--changeset hub:0027-drift-fixes
--comment: hub.drift_fixes
--rollback DROP TABLE hub.drift_fixes;
CREATE TABLE hub.drift_fixes (
    id                  bigint      GENERATED ALWAYS AS IDENTITY,
    target_database_id  bigint      NOT NULL,
    drift_check_id      bigint      NOT NULL,
    script_sql          text        NOT NULL,
    status              text        NOT NULL DEFAULT 'awaiting_dba',
    decided_by          bigint,
    decided_at          timestamptz,
    reason              text,
    log                 text,
    created_at          timestamptz NOT NULL DEFAULT now(),
    started_at          timestamptz,
    finished_at         timestamptz,
    CONSTRAINT pk_drift_fixes PRIMARY KEY (id),
    CONSTRAINT fk_drift_fixes_target_database_id FOREIGN KEY (target_database_id)
        REFERENCES hub.target_databases (id) ON DELETE CASCADE,
    CONSTRAINT fk_drift_fixes_drift_check_id FOREIGN KEY (drift_check_id) REFERENCES hub.drift_checks (id)
        ON DELETE CASCADE,
    CONSTRAINT fk_drift_fixes_decided_by FOREIGN KEY (decided_by) REFERENCES hub.users (id),
    CONSTRAINT ck_drift_fixes_status CHECK (status IN (
        'awaiting_dba', 'approved', 'running', 'applied', 'failed', 'rejected', 'superseded'))
);
CREATE INDEX ix_drift_fixes_target ON hub.drift_fixes (target_database_id, id DESC);
CREATE UNIQUE INDEX uq_drift_fixes_open ON hub.drift_fixes (target_database_id)
    WHERE status IN ('awaiting_dba', 'approved', 'running');
COMMENT ON TABLE hub.drift_fixes IS
    'Correções de drift por banco, abertas pelo deployer no amarelo. awaiting_dba → approved (DBA) → running → applied '
    'ou failed; rejected (DBA recusou); superseded (o drift mudou ou sumiu antes de rodar). Uma aberta por banco.';
COMMENT ON COLUMN hub.drift_fixes.script_sql IS 'SQL de volta ao esperado, o mesmo testado na cópia pela comparação.';
COMMENT ON COLUMN hub.drift_fixes.reason IS 'Motivo do DBA ao recusar, ou por que a correção foi substituída.';
GRANT SELECT, INSERT, UPDATE ON hub.drift_fixes TO hub_app;

--changeset hub:0027-drift-fixes-lint
--comment: drift_fixes.lint (avisos do lint do runner no SQL da correção)
--rollback ALTER TABLE hub.drift_fixes DROP COLUMN lint;
ALTER TABLE hub.drift_fixes ADD COLUMN lint jsonb;
COMMENT ON COLUMN hub.drift_fixes.lint IS
    'Achados do lint do runner (Squawk, sem a regra irreversible) no SQL da correção: [{rule, level, message, '
    'statement}]. A cópia não tem dados, então é o lint que avisa de lock e reescrita no banco real.';
