--liquibase formatted sql

-- Uma numeração só nas telas: a versão da demanda (1.2, 1.2.1). O version_number das migrations fica como ordem
-- interna de aplicação. A reversão passa a desfazer uma versão inteira (reverts_release_id).

--changeset hub:0033-release-label splitStatements:false
--comment: função release_label
--rollback DROP FUNCTION hub.release_label(bigint);
CREATE FUNCTION hub.release_label(p_release_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT r.major || '.' || r.minor || CASE WHEN r.patch > 0 THEN '.' || r.patch ELSE '' END
    FROM hub.releases r WHERE r.id = p_release_id AND r.minor IS NOT NULL
$$;
COMMENT ON FUNCTION hub.release_label(bigint) IS
    'Rótulo da versão (1.2 ou 1.2.1); nulo enquanto aberta ou sem versão.';

--changeset hub:0033-requests-reverts-release
--comment: requests.reverts_release_id
--rollback ALTER TABLE hub.requests DROP COLUMN reverts_release_id;
ALTER TABLE hub.requests
    ADD COLUMN reverts_release_id bigint,
    ADD CONSTRAINT fk_requests_reverts_release FOREIGN KEY (reverts_release_id) REFERENCES hub.releases (id);
CREATE INDEX ix_requests_reverts_release ON hub.requests (reverts_release_id) WHERE reverts_release_id IS NOT NULL;
COMMENT ON COLUMN hub.requests.reverts_release_id IS
    'Versão que esta requisição desfaz inteira (Reverter… no banco). Entra como patch dessa versão.';
