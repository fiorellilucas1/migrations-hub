--liquibase formatted sql

-- Permissão de usar o hub "como outra pessoa" (seletor de usuário no topo, no modo github). É dada a poucas
-- pessoas (quem mantém o hub); hoje só por SQL, depois pelo painel admin de permissões. Quem está como outra
-- pessoa faz o que as permissões dela permitem; cada troca fica no log da API.

--changeset hub:0014-users-can-impersonate
--comment: hub.users.can_impersonate
--rollback ALTER TABLE hub.users DROP COLUMN can_impersonate;
ALTER TABLE hub.users ADD COLUMN can_impersonate boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN hub.users.can_impersonate IS
    'Pode usar o hub como outra pessoa (seletor no topo). Quem mantém o hub; vai para o painel admin.';
