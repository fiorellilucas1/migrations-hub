--liquibase formatted sql

-- Reverter uma versão para a frente: a reversão é uma requisição nova (modo SQL, com o rollback da versão
-- como SQL) que vira a próxima versão. reverts_version liga a reversão à versão que ela desfaz.

--changeset hub:0010-requests-reverts-version
--comment: requests.reverts_version
ALTER TABLE hub.requests ADD COLUMN reverts_version integer;
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_reverts_version CHECK (reverts_version IS NULL OR reverts_version > 0);
COMMENT ON COLUMN hub.requests.reverts_version IS
    'Versão que esta requisição desfaz (reversão para a frente). Nulo nas requisições comuns.';
--rollback ALTER TABLE hub.requests DROP COLUMN reverts_version;
