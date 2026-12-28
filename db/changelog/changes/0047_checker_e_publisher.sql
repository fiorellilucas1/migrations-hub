--liquibase formatted sql

-- O hub-runner virou hub-checker e o hub-worker virou hub-publisher, os mesmos nomes dos usuários deles no banco
-- (hub_checker e hub_publisher, em db/roles.sql). Aqui mudam o sinal de vida e os comentários; as filas não mudam.

--changeset hub:0047-heartbeat-checker-publisher
--comment: process_heartbeats.service: runner -> checker, worker -> publisher
--rollback ALTER TABLE hub.process_heartbeats DROP CONSTRAINT ck_process_heartbeats_service;
--rollback UPDATE hub.process_heartbeats SET service = CASE service WHEN 'checker' THEN 'runner' WHEN 'publisher' THEN 'worker' ELSE service END;
--rollback ALTER TABLE hub.process_heartbeats ADD CONSTRAINT ck_process_heartbeats_service CHECK (service IN ('runner', 'worker', 'deployer', 'notifier'));
ALTER TABLE hub.process_heartbeats DROP CONSTRAINT ck_process_heartbeats_service;
UPDATE hub.process_heartbeats
   SET service = CASE service WHEN 'runner' THEN 'checker' WHEN 'worker' THEN 'publisher' ELSE service END;
ALTER TABLE hub.process_heartbeats ADD CONSTRAINT ck_process_heartbeats_service
    CHECK (service IN ('checker', 'publisher', 'deployer', 'notifier'));

--changeset hub:0047-comments-checker-publisher
--comment: comentários do banco com os nomes novos
--rollback empty
COMMENT ON COLUMN hub.process_heartbeats.activity IS
    'O que ele está fazendo: idle, disabled (notifier sem token), check, schema (checker), publish (publisher), '
    'deploy, drift_check, drift_fix (deployer), notify (notifier).';
COMMENT ON COLUMN hub.requests.publish_error IS
    'Último erro do publisher ao publicar no Git. Nulo quando a última tentativa deu certo.';
COMMENT ON COLUMN hub.requests.publish_failures IS
    'Falhas seguidas do publisher ao publicar no Git. Zera quando publica.';
COMMENT ON COLUMN hub.requests.publish_retry_at IS
    'Antes disso o publisher não tenta publicar de novo (espera crescente depois de cada falha). Nulo: pode tentar já.';
COMMENT ON COLUMN hub.requests.awaiting_dba_since IS
    'Quando a requisição entrou em awaiting_dba pela última vez (o checker grava). Base do lembrete do @database.';
COMMENT ON COLUMN hub.drift_fixes.lint IS
    'Achados do lint do checker (Squawk, sem a regra irreversible) no SQL da correção: [{rule, level, message, '
    'statement}]. A cópia não tem dados, então é o lint que avisa de lock e reescrita no banco real.';
COMMENT ON TABLE hub.scope_schema IS
    'Schema de cada escopo depois da baseline + main (versão main_version), lido pelo checker. columns: '
    '{"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}}; objects: {indexes, foreign_keys, sequences}.';
