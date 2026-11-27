--liquibase formatted sql

-- Branch do PR da requisição: definida na primeira publicação e fixa depois, mesmo que o título mude.
-- publish_error: último erro do worker ao publicar no Git (nulo quando a última tentativa deu certo).

--changeset hub:0005-requests-branch
--comment: branch e publish_error em requests
--rollback ALTER TABLE hub.requests DROP COLUMN publish_error, DROP COLUMN branch;
ALTER TABLE hub.requests
    ADD COLUMN branch text,
    ADD COLUMN publish_error text,
    ADD CONSTRAINT uq_requests_branch UNIQUE (branch);
COMMENT ON COLUMN hub.requests.branch IS
    'Branch do PR (migration/<id>-<slug>), definida na primeira publicação e fixa depois.';
COMMENT ON COLUMN hub.requests.publish_error IS
    'Último erro do worker ao publicar no Git. Nulo quando a última tentativa deu certo.';
