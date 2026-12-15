--liquibase formatted sql

-- Aprovar já põe a requisição na versão da demanda: o merge deixa de ser um passo separado. O status `approved` fica só
-- para quem foi aprovado antes desta mudança e ainda não entrou numa versão.
--
-- Fechar passa a testar a versão inteira sobre a main atual, quando a main mudou desde o último check dela:
--   open → closing (POST /releases/{id}/close) → o runner testa e grava checked_main → o worker numera e grava no Git → closed
-- Se o teste falha, volta para open com o motivo em close_error.

--changeset hub:0037-releases-close-check
--comment: pedido de fechamento, teste da versão e motivo da falha em releases
--rollback REVOKE DELETE ON hub.releases FROM hub_app;
--rollback ALTER TABLE hub.releases DROP CONSTRAINT ck_releases_closing, DROP COLUMN checked_main, DROP COLUMN close_error, DROP COLUMN close_requested_by;
ALTER TABLE hub.releases
    ADD COLUMN close_requested_by bigint,
    ADD COLUMN close_error text,
    ADD COLUMN checked_main bigint,
    ADD CONSTRAINT fk_releases_close_requested_by FOREIGN KEY (close_requested_by) REFERENCES hub.users (id),
    ADD CONSTRAINT ck_releases_closing CHECK (status <> 'closing' OR close_requested_by IS NOT NULL);
-- A versão aberta que fica vazia (a última requisição saiu dela) é apagada.
GRANT DELETE ON hub.releases TO hub_app;
COMMENT ON COLUMN hub.releases.close_requested_by IS 'Quem pediu para fechar: vira closed_by quando o teste da versão passa.';
COMMENT ON COLUMN hub.releases.close_error IS 'Por que o último fechamento não saiu (o teste da versão falhou, ou o Git).';
COMMENT ON COLUMN hub.releases.checked_main IS
    'Em closing: o maior version_number da main (do escopo) sobre o qual o teste da versão passou. Nulo: falta testar.';
COMMENT ON COLUMN hub.releases.patch IS
    '0 na versão; 1, 2… nas versões abertas depois que a da demanda fechou (parent_id aponta a versão).';

-- Só as regras de fábrica que ninguém mexeu (o texto ainda é o original).
--changeset hub:0037-alertas-aprovada-ja-na-versao splitStatements:false
--comment: aviso de aprovada diz a versão; o de merge repetiria o mesmo aviso
--rollback UPDATE hub.alert_rules SET template = jsonb_set(template, '{description}', to_jsonb('Sua requisição foi **aprovada**. O próximo passo é o merge.'::text)) WHERE seed_key = 'request.approved' AND template->>'description' = 'Sua requisição foi **aprovada** e entrou na versão {{versao}}.';
--rollback UPDATE hub.alert_rules SET enabled = true WHERE seed_key = 'request.merged' AND template->>'description' = '{{quem_fez}} fez o merge da sua requisição. Ela já pode ir para o deploy.';
UPDATE hub.alert_rules
   SET template = jsonb_set(template, '{description}', to_jsonb('Sua requisição foi **aprovada** e entrou na versão {{versao}}.'::text))
 WHERE seed_key = 'request.approved' AND template->>'description' = 'Sua requisição foi **aprovada**. O próximo passo é o merge.';
UPDATE hub.alert_rules SET enabled = false
 WHERE seed_key = 'request.merged'
   AND template->>'description' = '{{quem_fez}} fez o merge da sua requisição. Ela já pode ir para o deploy.';
