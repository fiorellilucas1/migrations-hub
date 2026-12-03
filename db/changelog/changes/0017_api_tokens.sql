--liquibase formatted sql

-- Integração com IA: cada pessoa gera tokens pessoais na tela "Integrar ao Claude" e o cliente MCP (Claude
-- Code, Cursor...) manda o token em Authorization: Bearer. O hub guarda só o hash SHA-256 do token; o token em
-- si aparece uma única vez, na criação. Revogar é marcar revoked_at (o histórico fica).
--
-- requests.created_via diz por onde a requisição nasceu: web (tela) ou mcp (cliente de IA).

--changeset hub:0017-api-tokens
--comment: hub.api_tokens e requests.created_via
--rollback ALTER TABLE hub.requests DROP COLUMN created_via;
--rollback DROP TABLE hub.api_tokens;
CREATE TABLE hub.api_tokens (
    id            bigint      GENERATED ALWAYS AS IDENTITY,
    user_id       bigint      NOT NULL,
    name          text        NOT NULL,
    token_hash    text        NOT NULL,
    token_prefix  text        NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz,
    last_used_at  timestamptz,
    revoked_at    timestamptz,
    CONSTRAINT pk_api_tokens PRIMARY KEY (id),
    CONSTRAINT fk_api_tokens_user_id FOREIGN KEY (user_id) REFERENCES hub.users (id),
    CONSTRAINT uq_api_tokens_token_hash UNIQUE (token_hash),
    CONSTRAINT ck_api_tokens_name CHECK (length(btrim(name)) BETWEEN 1 AND 60)
);
CREATE INDEX ix_api_tokens_user_id ON hub.api_tokens (user_id);
COMMENT ON TABLE hub.api_tokens IS
    'Tokens pessoais do MCP (integração com IA). Só o hash SHA-256; o token aparece uma vez, na criação.';
GRANT SELECT, INSERT, UPDATE ON hub.api_tokens TO hub_app;

ALTER TABLE hub.requests ADD COLUMN created_via text NOT NULL DEFAULT 'web';
ALTER TABLE hub.requests ADD CONSTRAINT ck_requests_created_via CHECK (created_via IN ('web', 'mcp'));
COMMENT ON COLUMN hub.requests.created_via IS 'Por onde a requisição nasceu: web (tela) ou mcp (cliente de IA).';
