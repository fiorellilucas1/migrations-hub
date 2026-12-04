--liquibase formatted sql

-- Bancos de destino cadastrados pela tela de Gestão: a conexão fica aqui, com a senha cifrada (Fernet, chave
-- HUB_SECRETS_KEY, que só a API e o deployer têm; a senha nunca volta para a tela). No cadastro, o deployer testa a
-- conexão, tira o pg_dump --schema-only e registra a baseline (v0) do escopo do banco (<cliente>:<ambiente>).
-- connection_ref (o nome de um secret em variáveis de ambiente do deployer) continua para os testes.

--changeset hub:0020-target-connection
--comment: conexão cifrada e estado da baseline em target_databases
--rollback ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_connection;
--rollback ALTER TABLE hub.target_databases DROP CONSTRAINT ck_target_databases_baseline_status;
--rollback ALTER TABLE hub.target_databases DROP COLUMN host, DROP COLUMN port, DROP COLUMN dbname, DROP COLUMN username, DROP COLUMN password_enc, DROP COLUMN baseline_status, DROP COLUMN baseline_error, DROP COLUMN baseline_requested_at, DROP COLUMN baseline_at, DROP COLUMN created_by;
--rollback ALTER TABLE hub.target_databases ALTER COLUMN connection_ref SET NOT NULL;
ALTER TABLE hub.target_databases
    ADD COLUMN host                  text,
    ADD COLUMN port                  integer,
    ADD COLUMN dbname                text,
    ADD COLUMN username              text,
    ADD COLUMN password_enc          bytea,
    ADD COLUMN baseline_status       text,
    ADD COLUMN baseline_error        text,
    ADD COLUMN baseline_requested_at timestamptz,
    ADD COLUMN baseline_at           timestamptz,
    ADD COLUMN created_by            bigint REFERENCES hub.users (id);
ALTER TABLE hub.target_databases ALTER COLUMN connection_ref DROP NOT NULL;
ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_connection
    CHECK (connection_ref IS NOT NULL OR (host IS NOT NULL AND port IS NOT NULL AND dbname IS NOT NULL
                                         AND username IS NOT NULL AND password_enc IS NOT NULL));
ALTER TABLE hub.target_databases ADD CONSTRAINT ck_target_databases_baseline_status
    CHECK (baseline_status IS NULL OR baseline_status IN ('pending', 'running', 'ok', 'error'));
COMMENT ON COLUMN hub.target_databases.password_enc IS
    'Senha cifrada (Fernet, HUB_SECRETS_KEY). Só o deployer decifra; a API só cifra e grava.';
COMMENT ON COLUMN hub.target_databases.baseline_status IS
    'A v0 do banco: pending (pedida), running, ok (registrada em hub.baselines) ou error (baseline_error diz o motivo).';
