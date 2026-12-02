--liquibase formatted sql

-- O modo guiado navega pelo schema do escopo: além das colunas (agora com tipo, PK, identity e posição), o
-- runner guarda índices, chaves estrangeiras e sequências. Os estados lidos antes ficam sem esses dados, então
-- são apagados e o runner lê de novo.

--changeset hub:0013-scope-schema-objects
--comment: hub.scope_schema.objects
--rollback ALTER TABLE hub.scope_schema DROP COLUMN objects;
ALTER TABLE hub.scope_schema ADD COLUMN objects jsonb NOT NULL DEFAULT '{}';
DELETE FROM hub.scope_schema;
COMMENT ON TABLE hub.scope_schema IS
    'Schema de cada escopo depois da baseline + main (versão main_version), lido pelo runner. columns: '
    '{"schema.tabela.coluna": {type, default, nullable, identity, pk, pos}}; objects: {indexes, foreign_keys, sequences}.';
