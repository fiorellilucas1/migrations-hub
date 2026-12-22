--liquibase formatted sql

-- Espera entre tentativas de publicação. Quando o Git falha, o worker marca quantas falhas seguidas a requisição
-- tem e a partir de quando ela pode ser tentada de novo (30 s, 1 min, 2 min... até 10 min). Até lá ela fica fora
-- da fila, e as outras requisições seguem. Publicar com sucesso zera as duas.

--changeset hub:0044-publish-backoff
--comment: publish_failures e publish_retry_at em requests
--rollback ALTER TABLE hub.requests DROP COLUMN publish_retry_at, DROP COLUMN publish_failures;
ALTER TABLE hub.requests
    ADD COLUMN publish_failures integer NOT NULL DEFAULT 0,
    ADD COLUMN publish_retry_at timestamptz,
    ADD CONSTRAINT ck_requests_publish_failures CHECK (publish_failures >= 0);
COMMENT ON COLUMN hub.requests.publish_failures IS
    'Falhas seguidas do worker ao publicar no Git. Zera quando publica.';
COMMENT ON COLUMN hub.requests.publish_retry_at IS
    'Antes disso o worker não tenta publicar de novo (espera crescente depois de cada falha). Nulo: pode tentar já.';
