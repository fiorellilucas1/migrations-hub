-- Baseline fictícia para desenvolvimento e testes do checker: o "banco atual" antes das migrations do hub.
-- Em uso manual, HUB_BASELINE_FILE pode apontar para um dump só de schema (pg_dump -Fc --schema-only),
-- que nunca vai para o repositório.
CREATE SCHEMA iam;

CREATE TABLE iam.member (
    id bigint PRIMARY KEY,
    name text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE iam.member_login (
    id bigint PRIMARY KEY,
    member_id bigint NOT NULL REFERENCES iam.member (id),
    logged_at timestamptz NOT NULL
);
