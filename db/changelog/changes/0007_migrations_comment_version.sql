--liquibase formatted sql

-- Backend 4a (28/11): a versão não vira tag no Liquibase. O comentário da tabela dizia que sim.

--changeset hub:0007-migrations-comment-version
--comment: comentário de migrations sem a tag do Liquibase
--rollback COMMENT ON TABLE hub.migrations IS 'Uma linha por commit do PR. O SQL e o rollback ficam no changelog, no Git; o registro de aplicação fica na databasechangelog de cada banco. version_number é dado no merge e vira a tag v<number> no Liquibase.';
COMMENT ON TABLE hub.migrations IS
    'Uma linha por commit do PR. O SQL e o rollback ficam no changelog, no Git; o registro de aplicação fica '
    'na databasechangelog de cada banco. version_number é dado no merge (inteiro global, na ordem dos merges) '
    'e define a ordem de aplicação, que o hub também grava em changelogs/changelog.yaml na main.';
