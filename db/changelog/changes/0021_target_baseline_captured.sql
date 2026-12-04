--liquibase formatted sql

-- A v0 em duas etapas: o deployer (o único que conecta nos bancos, só leitura no Git) tira o schema e guarda aqui
-- (baseline_status = captured); o worker (quem grava no repositório de changelogs) registra a baseline e limpa.

--changeset hub:0021-target-baseline-captured
--comment: target_databases.baseline_sql e status captured
--rollback ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_baseline_status;
--rollback ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_baseline_status CHECK (baseline_status IS NULL OR baseline_status IN ('pending', 'running', 'ok', 'error'));
--rollback ALTER TABLE hub.target_databases DROP COLUMN baseline_sql;
ALTER TABLE hub.target_databases ADD COLUMN baseline_sql text;
ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_baseline_status;
ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_baseline_status
    CHECK (baseline_status IS NULL OR baseline_status IN ('pending', 'running', 'captured', 'ok', 'error'));
COMMENT ON COLUMN hub.target_databases.baseline_sql IS
    'O schema tirado pelo deployer, esperando o worker registrar como v0 (baseline_status captured). Depois, nulo.';
