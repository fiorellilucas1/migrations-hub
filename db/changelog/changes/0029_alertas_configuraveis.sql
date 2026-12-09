--liquibase formatted sql

-- Alertas configuráveis: o gestor monta regras na Gestão > Alertas (evento → destinos → mensagem), em vez de avisos
-- fixos no código. O código só grava o evento em hub.alert_events, na mesma transação da mudança; o hub-notifier
-- cruza o evento com as regras ativas, monta a mensagem de cada regra e grava as entregas em hub.notifications.
-- Os 6 avisos por DM e o lembrete da Fila do DBA que existiam viram regras pré-cadastradas (seed_key), editáveis.

--changeset hub:0029-alert-rules
--comment: hub.alert_rules (regras de alerta do Discord)
--rollback DROP TABLE hub.alert_rules;
CREATE TABLE hub.alert_rules (
    id                bigint      GENERATED ALWAYS AS IDENTITY,
    name              text        NOT NULL,
    event             text        NOT NULL,
    enabled           boolean     NOT NULL DEFAULT true,
    conditions        jsonb       NOT NULL DEFAULT '{}',
    channel_id        text,
    role_ids          text[]      NOT NULL DEFAULT '{}',
    user_ids          bigint[]    NOT NULL DEFAULT '{}',
    mention_user_ids  bigint[]    NOT NULL DEFAULT '{}',
    dm_requester      boolean     NOT NULL DEFAULT false,
    dm_actor          boolean     NOT NULL DEFAULT false,
    template          jsonb       NOT NULL,
    params            jsonb       NOT NULL DEFAULT '{}',
    seed_key          text,
    created_by        bigint,
    updated_by        bigint,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_alert_rules PRIMARY KEY (id),
    CONSTRAINT uq_alert_rules_seed_key UNIQUE (seed_key),
    CONSTRAINT fk_alert_rules_created_by FOREIGN KEY (created_by) REFERENCES hub.users (id) ON DELETE SET NULL,
    CONSTRAINT fk_alert_rules_updated_by FOREIGN KEY (updated_by) REFERENCES hub.users (id) ON DELETE SET NULL,
    CONSTRAINT ck_alert_rules_name CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    CONSTRAINT ck_alert_rules_event CHECK (event ~ '^[a-z_]+\.[a-z_]+$'),
    CONSTRAINT ck_alert_rules_channel_id CHECK (channel_id ~ '^[0-9]{5,25}$')
);
CREATE INDEX ix_alert_rules_event ON hub.alert_rules (event) WHERE enabled;
COMMENT ON TABLE hub.alert_rules IS
    'Regras de alerta do Discord, montadas na Gestão > Alertas. Cada regra: um evento do catálogo (app/alerts/catalog.py), '
    'condições, destinos (canal, cargos marcados, pessoas por DM ou marcadas no canal, quem pediu, quem fez) e o template '
    'da mensagem (layout novo ou antigo, emoji, cor, textos com {{variáveis}}, botões).';
COMMENT ON COLUMN hub.alert_rules.conditions IS
    'Filtros: scopes, environments, kinds (apply/rollback), colors (drift), skip_self (quem fez = quem pediu), '
    'requester_without_merge (só se quem pediu não pode fazer merge).';
COMMENT ON COLUMN hub.alert_rules.user_ids IS 'Usuários do hub que recebem DM (precisam ter vinculado o Discord).';
COMMENT ON COLUMN hub.alert_rules.mention_user_ids IS 'Usuários do hub marcados na mensagem do canal ({{pessoas}}).';
COMMENT ON COLUMN hub.alert_rules.template IS 'A mensagem: layout v2|embed, cor, emoji, textos com {{variáveis}}, detalhes, botões.';
COMMENT ON COLUMN hub.alert_rules.params IS 'Parâmetros do evento: stale_hours no lembrete da Fila do DBA.';
COMMENT ON COLUMN hub.alert_rules.seed_key IS 'Regra pré-cadastrada pelo hub (os avisos que existiam antes das regras).';
GRANT SELECT, INSERT, UPDATE, DELETE ON hub.alert_rules TO hub_app;

--changeset hub:0029-alert-events
--comment: hub.alert_events (eventos do fluxo, à espera do notifier)
--rollback DROP TABLE hub.alert_events;
CREATE TABLE hub.alert_events (
    id                  bigint      GENERATED ALWAYS AS IDENTITY,
    event               text        NOT NULL,
    request_id          bigint,
    deployment_id       bigint,
    target_database_id  bigint,
    drift_check_id      bigint,
    drift_fix_id        bigint,
    actor_user_id       bigint,
    subject_user_id     bigint,
    payload             jsonb       NOT NULL DEFAULT '{}',
    created_at          timestamptz NOT NULL DEFAULT now(),
    processed_at        timestamptz,
    CONSTRAINT pk_alert_events PRIMARY KEY (id),
    CONSTRAINT fk_alert_events_request_id FOREIGN KEY (request_id) REFERENCES hub.requests (id) ON DELETE CASCADE,
    CONSTRAINT fk_alert_events_deployment_id FOREIGN KEY (deployment_id) REFERENCES hub.deployments (id) ON DELETE CASCADE,
    CONSTRAINT fk_alert_events_target_database_id FOREIGN KEY (target_database_id) REFERENCES hub.target_databases (id)
        ON DELETE CASCADE,
    CONSTRAINT fk_alert_events_drift_check_id FOREIGN KEY (drift_check_id) REFERENCES hub.drift_checks (id) ON DELETE CASCADE,
    CONSTRAINT fk_alert_events_drift_fix_id FOREIGN KEY (drift_fix_id) REFERENCES hub.drift_fixes (id) ON DELETE CASCADE,
    CONSTRAINT fk_alert_events_actor_user_id FOREIGN KEY (actor_user_id) REFERENCES hub.users (id) ON DELETE SET NULL,
    CONSTRAINT fk_alert_events_subject_user_id FOREIGN KEY (subject_user_id) REFERENCES hub.users (id) ON DELETE CASCADE,
    CONSTRAINT ck_alert_events_event CHECK (event ~ '^[a-z_]+\.[a-z_]+$')
);
CREATE INDEX ix_alert_events_pending ON hub.alert_events (id) WHERE processed_at IS NULL;
COMMENT ON TABLE hub.alert_events IS
    'Eventos do fluxo (requisição, deploy, drift, gestão), gravados na mesma transação da mudança, só quando existe '
    'regra ativa para o evento. O hub-notifier processa (processed_at) e grava as entregas em hub.notifications.';
COMMENT ON COLUMN hub.alert_events.actor_user_id IS 'Quem fez a ação ({{quem_fez}}). Nulo: o próprio hub (checks, deployer).';
COMMENT ON COLUMN hub.alert_events.subject_user_id IS 'O usuário de quem o evento fala (permissões alteradas).';
GRANT SELECT, INSERT, UPDATE ON hub.alert_events TO hub_app;

--changeset hub:0029-notifications-deliveries
--comment: hub.notifications passa a ser a fila de entregas das regras (DM ou canal, com a mensagem pronta)
--rollback DELETE FROM hub.notifications WHERE kind = 'channel' OR event NOT IN ('awaiting_dba', 'rejected_auto', 'approved', 'rejected_dba', 'generation_failed', 'merged');
--rollback ALTER TABLE hub.notifications DROP CONSTRAINT ck_notifications_target, DROP CONSTRAINT ck_notifications_kind, DROP COLUMN rule_id, DROP COLUMN alert_event_id, DROP COLUMN kind, DROP COLUMN channel_id, DROP COLUMN message, ALTER COLUMN recipient_user_id SET NOT NULL, ADD CONSTRAINT ck_notifications_event CHECK (event IN ('awaiting_dba', 'rejected_auto', 'approved', 'rejected_dba', 'generation_failed', 'merged'));
ALTER TABLE hub.notifications
    DROP CONSTRAINT ck_notifications_event,
    ADD COLUMN rule_id         bigint,
    ADD COLUMN alert_event_id  bigint,
    ADD COLUMN kind            text NOT NULL DEFAULT 'dm',
    ADD COLUMN channel_id      text,
    ADD COLUMN message         jsonb,
    ALTER COLUMN recipient_user_id DROP NOT NULL,
    ADD CONSTRAINT fk_notifications_rule_id FOREIGN KEY (rule_id) REFERENCES hub.alert_rules (id) ON DELETE CASCADE,
    ADD CONSTRAINT fk_notifications_alert_event_id FOREIGN KEY (alert_event_id) REFERENCES hub.alert_events (id)
        ON DELETE CASCADE,
    ADD CONSTRAINT ck_notifications_kind CHECK (kind IN ('dm', 'channel')),
    ADD CONSTRAINT ck_notifications_target CHECK (
        (kind = 'dm' AND recipient_user_id IS NOT NULL) OR (kind = 'channel' AND channel_id IS NOT NULL));
COMMENT ON TABLE hub.notifications IS
    'Entregas no Discord: uma por destino de cada regra (DM de uma pessoa ou um canal), com a mensagem já montada. '
    'pending → sent; skipped (sem Discord vinculado, ou DMs fechadas: aí vai só um aviso sem conteúdo no canal do '
    'sistema); failed (o Discord recusou ou desistiu depois de várias tentativas).';
COMMENT ON COLUMN hub.notifications.message IS 'A mensagem pronta (JSON da API do Discord), montada quando o evento foi processado.';
COMMENT ON COLUMN hub.notifications.payload IS 'Sem uso nas entregas das regras; ficou dos avisos fixos de antes.';

--changeset hub:0029-seed-rules
--comment: os avisos que existiam viram regras pré-cadastradas, com o mesmo texto
--rollback DELETE FROM hub.alert_rules WHERE seed_key IS NOT NULL;
INSERT INTO hub.alert_rules (name, event, dm_requester, seed_key, conditions, template) VALUES
('Entrou na Fila do DBA', 'request.awaiting_dba', true, 'request.awaiting_dba', '{}',
 '{"layout": "v2", "color": 5793266, "emoji": {"unicode": "ℹ️"}, "content": "", "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "", "description": "Os testes passaram e sua requisição entrou na **Fila do DBA**. Agora é aguardar a aprovação.", "details": [{"kind": "field", "name": "Escopo", "value": "`{{escopo}}`", "inline": true}, {"kind": "field", "name": "Testes", "value": "passaram", "inline": true}], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "", "buttons": [{"label": "Abrir requisição", "emoji": null, "link": "requisicao", "url": ""}]}'),
('Reprovada nos checks', 'request.rejected_auto', true, 'request.rejected_auto', '{}',
 '{"layout": "v2", "color": 15548997, "emoji": {"unicode": "❌"}, "content": "", "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "", "description": "O teste automático reprovou sua requisição antes de ela chegar ao DBA.", "details": [{"kind": "code", "name": "Motivo", "value": "{{motivo}}", "inline": false}], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "", "buttons": [{"label": "Corrigir requisição", "emoji": null, "link": "corrigir", "url": ""}]}'),
('Requisição aprovada', 'request.approved', true, 'request.approved', '{}',
 '{"layout": "v2", "color": 2336090, "emoji": {"unicode": "✅"}, "content": "", "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "", "description": "Sua requisição foi **aprovada**. O próximo passo é o merge.", "details": [{"kind": "field", "name": "Aprovada por", "value": "{{quem_fez}}", "inline": true}, {"kind": "field", "name": "Escopo", "value": "`{{escopo}}`", "inline": true}], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "", "buttons": [{"label": "Abrir requisição", "emoji": null, "link": "requisicao", "url": ""}]}'),
('Reprovada pelo DBA', 'request.rejected_dba', true, 'request.rejected_dba', '{}',
 '{"layout": "v2", "color": 15548997, "emoji": {"unicode": "❌"}, "content": "", "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "", "description": "{{quem_fez}} reprovou sua requisição.", "details": [{"kind": "quote", "name": "Motivo", "value": "{{motivo}}", "inline": false}], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "", "buttons": [{"label": "Corrigir requisição", "emoji": null, "link": "corrigir", "url": ""}]}'),
('Falha na geração', 'request.generation_failed', true, 'request.generation_failed', '{}',
 '{"layout": "v2", "color": 15548997, "emoji": {"unicode": "❌"}, "content": "", "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "", "description": "Não deu pra gerar a migration a partir do seu pedido.", "details": [{"kind": "code", "name": "Erro", "value": "{{erro}}", "inline": false}], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "", "buttons": [{"label": "Corrigir requisição", "emoji": null, "link": "corrigir", "url": ""}]}'),
('Merge feito', 'request.merged', true, 'request.merged', '{"requester_without_merge": true}',
 '{"layout": "v2", "color": 5793266, "emoji": {"unicode": "ℹ️"}, "content": "", "title": "#{{requisicao.id}} · {{requisicao.titulo}}", "title_link": "requisicao", "author": "", "description": "{{quem_fez}} fez o merge da sua requisição. Ela já pode ir para o deploy.", "details": [{"kind": "field", "name": "Versão", "value": "{{versao}}", "inline": true}], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "", "buttons": [{"label": "Abrir requisição", "emoji": null, "link": "requisicao", "url": ""}]}'),
('Fila do DBA parada', 'queue.dba_stale', false, 'queue.dba_stale', '{}',
 '{"layout": "v2", "color": 5793266, "emoji": {"unicode": "ℹ️"}, "content": "", "title": "Fila do DBA", "title_link": "", "author": "", "description": "{{cargos}} {{quantidade_texto}} na Fila do DBA há mais de {{horas}} h úteis", "details": [], "thumbnail": "", "image": "", "footer": {"text": "Hub de Migrations", "timestamp": true}, "item": "`#{{requisicao.id}}` {{requisicao.titulo}}\n-# parada há {{horas_parada}} h úteis", "buttons": [{"label": "Abrir Fila do DBA", "emoji": null, "link": "fila", "url": ""}]}');
UPDATE hub.alert_rules SET params = '{"stale_hours": 6}' WHERE seed_key = 'queue.dba_stale';

--changeset hub:0029-pending-to-events
--comment: os avisos que estavam na fila (formato antigo, sem a mensagem pronta) viram eventos para as regras
--rollback SELECT 1;
INSERT INTO hub.alert_events (event, request_id, actor_user_id, payload, created_at)
SELECT 'request.' || n.event, n.request_id, u.id, n.payload, n.created_at
FROM hub.notifications n
LEFT JOIN hub.users u ON u.id = (n.payload->>'by_user_id')::bigint
WHERE n.status = 'pending' AND n.message IS NULL AND n.request_id IS NOT NULL;
UPDATE hub.notifications SET status = 'skipped', last_error = 'virou evento das regras de alerta (0029)'
WHERE status = 'pending' AND message IS NULL;

--changeset hub:0029-dba-queue-reminders-rule
--comment: hub.dba_queue_reminders por regra (cada regra de lembrete tem o próprio controle)
--rollback DELETE FROM hub.dba_queue_reminders WHERE rule_id <> (SELECT id FROM hub.alert_rules WHERE seed_key = 'queue.dba_stale');
--rollback ALTER TABLE hub.dba_queue_reminders DROP CONSTRAINT pk_dba_queue_reminders, DROP COLUMN rule_id, ADD CONSTRAINT pk_dba_queue_reminders PRIMARY KEY (request_id);
ALTER TABLE hub.dba_queue_reminders ADD COLUMN rule_id bigint;
UPDATE hub.dba_queue_reminders SET rule_id = (SELECT id FROM hub.alert_rules WHERE seed_key = 'queue.dba_stale');
ALTER TABLE hub.dba_queue_reminders
    ALTER COLUMN rule_id SET NOT NULL,
    DROP CONSTRAINT pk_dba_queue_reminders,
    ADD CONSTRAINT pk_dba_queue_reminders PRIMARY KEY (rule_id, request_id),
    ADD CONSTRAINT fk_dba_queue_reminders_rule_id FOREIGN KEY (rule_id) REFERENCES hub.alert_rules (id) ON DELETE CASCADE;
COMMENT ON TABLE hub.dba_queue_reminders IS
    'Quando cada requisição apareceu no último lembrete de cada regra da Fila do DBA. Ela só volta a aparecer depois '
    'de mais N horas úteis (params.stale_hours da regra).';
GRANT DELETE ON hub.dba_queue_reminders TO hub_app;
