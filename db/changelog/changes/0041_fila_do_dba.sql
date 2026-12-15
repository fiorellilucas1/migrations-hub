--liquibase formatted sql

-- A Fila do DBA numa definição só. Antes, cada tela contava do seu jeito: o menu e a home contavam todo status
-- `awaiting_dba`, a fila tirava quem está sendo testado de novo (o recheck depois de um merge mantém o status) e a home
-- não olhava a decisão. Agora a fila, o menu, a home, a lista de requisições e o lembrete leem esta view.

--changeset hub:0041-dba-queue-view splitStatements:false
--comment: view dba_queue (as requisições que o DBA pode decidir agora)
--rollback DROP VIEW hub.dba_queue;
CREATE VIEW hub.dba_queue AS
SELECT r.id AS request_id,
       lm.id AS migration_id,
       coalesce(r.awaiting_dba_since, r.updated_at) AS since
FROM hub.requests r
JOIN LATERAL (SELECT max(m.id) AS id FROM hub.migrations m WHERE m.request_id = r.id) lm ON true
WHERE r.status = 'awaiting_dba'
  AND hub.check_batch_status(lm.id) = 'succeeded'
  AND NOT EXISTS (SELECT 1 FROM hub.decisions d WHERE d.migration_id = lm.id AND d.origin = 'dba');
COMMENT ON VIEW hub.dba_queue IS
    'Fila do DBA: requisições em awaiting_dba cujo commit mais recente passou na última rodada de checks e não tem '
    'decisão de DBA. Uma awaiting_dba fora daqui está sendo testada de novo (recheck depois de um merge) e conta como '
    'em checks.';
GRANT SELECT ON hub.dba_queue TO hub_app;
