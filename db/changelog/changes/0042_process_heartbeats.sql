--liquibase formatted sql

-- Sinal de vida dos processos (runner, worker, deployer, notifier) para a tela Status: cada um grava, de poucos em
-- poucos segundos, quem ele é e o que está fazendo. Sem sinal recente, a tela mostra o processo como sem sinal.

--changeset hub:0042-process-heartbeats
--comment: hub.process_heartbeats
--rollback DROP TABLE hub.process_heartbeats;
CREATE TABLE hub.process_heartbeats (
    service         text        NOT NULL,
    instance        text        NOT NULL,
    pid             integer     NOT NULL,
    started_at      timestamptz NOT NULL,
    seen_at         timestamptz NOT NULL DEFAULT now(),
    activity        text        NOT NULL DEFAULT 'idle',
    activity_since  timestamptz NOT NULL DEFAULT now(),
    ref             jsonb       NOT NULL DEFAULT '{}',
    CONSTRAINT pk_process_heartbeats PRIMARY KEY (service, instance),
    CONSTRAINT ck_process_heartbeats_service CHECK (service IN ('runner', 'worker', 'deployer', 'notifier'))
);
COMMENT ON TABLE hub.process_heartbeats IS
    'Último sinal de cada processo, um por contêiner (instance = hostname). Gravado por uma thread do próprio processo; '
    'o sinal de um contêiner que sumiu há mais de um dia sai quando outro do mesmo serviço sobe.';
COMMENT ON COLUMN hub.process_heartbeats.activity IS
    'O que ele está fazendo: idle, disabled (notifier sem token), check, release, schema (runner), publish, '
    'finish_release (worker), deploy, drift_check, drift_fix (deployer), notify (notifier).';
COMMENT ON COLUMN hub.process_heartbeats.ref IS
    'De quem é o trabalho: check_run_id, release_id, scope, request_id, deployment_id, drift_check_id, drift_fix_id; '
    'e o passo (step), quando o processo conta.';
GRANT SELECT, INSERT, UPDATE, DELETE ON hub.process_heartbeats TO hub_app;
