--liquibase formatted sql

-- Estado das colunas de cada escopo (baseline + main), lido pelo runner. A geração do modo guiado usa esse
-- estado para os rollbacks que dependem do valor anterior (default anterior, nulabilidade).

--changeset hub:0011-scope-schema
--comment: hub.scope_schema
--rollback DROP TABLE hub.scope_schema;
CREATE TABLE hub.scope_schema (
    scope        text PRIMARY KEY,
    main_version integer NOT NULL,
    baseline     text NOT NULL,
    columns      jsonb NOT NULL,
    taken_at     timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE hub.scope_schema IS
    'Colunas de cada escopo depois da baseline + main (versão main_version): {"schema.tabela.coluna": {"default", "nullable"}}. Escrita pelo runner.';
GRANT SELECT, INSERT, UPDATE ON hub.scope_schema TO hub_app;

--changeset hub:0011-requests-schema-facts
--comment: requests.schema_facts e schema_version
--rollback ALTER TABLE hub.requests DROP COLUMN schema_facts, DROP COLUMN schema_version;
ALTER TABLE hub.requests ADD COLUMN schema_facts jsonb, ADD COLUMN schema_version integer;
COMMENT ON COLUMN hub.requests.schema_facts IS
    'Estado das colunas usadas pela geração (lido de scope_schema na criação ou correção). Nulo se nenhuma operação precisa.';
COMMENT ON COLUMN hub.requests.schema_version IS 'Versão da main do estado em schema_facts.';
