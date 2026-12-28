--liquibase formatted sql

-- O banco do hub separado por assunto: as tabelas saem do schema hub e vão cada uma para o schema do assunto dela.
-- SET SCHEMA só muda o catálogo: os dados, os índices, as FKs, as sequências de identity e os GRANTs das tabelas vão
-- junto. No hub fica só o process_heartbeats (os processos do próprio hub). Os serviços acham as tabelas pelo
-- search_path (SEARCH_PATH, em backend/app/db.py): os nomes de tabela continuam únicos no banco inteiro.
-- Os serviços da versão anterior não funcionam com este schema: pare-os antes (docs/uso.md, seção 2).

--changeset hub:0048-schemas
--comment: um schema por assunto, com USAGE para o hub_app
--rollback DROP SCHEMA local;
--rollback DROP SCHEMA notify;
--rollback DROP SCHEMA drift;
--rollback DROP SCHEMA lint;
--rollback DROP SCHEMA flow;
--rollback DROP SCHEMA scope;
--rollback DROP SCHEMA auth;
CREATE SCHEMA auth;
COMMENT ON SCHEMA auth IS 'Pessoas e acesso: usuários, cargos, permissões, chaves do MCP e contas vinculadas.';
CREATE SCHEMA scope;
COMMENT ON SCHEMA scope IS 'Escopos: a v0, o schema lido e os bancos de destino de cada um.';
CREATE SCHEMA flow;
COMMENT ON SCHEMA flow IS 'O caminho de uma mudança: requisição, migration, check, decisão, versão e deploy.';
CREATE SCHEMA lint;
COMMENT ON SCHEMA lint IS 'Regras do linter que o gestor muda na Gestão.';
CREATE SCHEMA drift;
COMMENT ON SCHEMA drift IS 'Comparações de drift e as correções delas.';
CREATE SCHEMA notify;
COMMENT ON SCHEMA notify IS 'Alertas do Discord: regras, eventos, entregas e lembretes.';
CREATE SCHEMA local;
COMMENT ON SCHEMA local IS 'Ambientes locais: o agente de cada pessoa, os containers e a fila dele.';
COMMENT ON SCHEMA hub IS 'Os processos do próprio hub: o sinal de vida que a tela Status mostra.';
GRANT USAGE ON SCHEMA auth, scope, flow, lint, drift, notify, local TO hub_app;

--changeset hub:0048-move-tables
--comment: tabelas, views, sequências e funções nos schemas novos
--rollback ALTER TABLE auth.users SET SCHEMA hub;
--rollback ALTER TABLE auth.user_permission_changes SET SCHEMA hub;
--rollback ALTER TABLE auth.cargos SET SCHEMA hub;
--rollback ALTER TABLE auth.api_tokens SET SCHEMA hub;
--rollback ALTER TABLE auth.jira_accounts SET SCHEMA hub;
--rollback ALTER TABLE scope.scopes SET SCHEMA hub;
--rollback ALTER TABLE scope.target_databases SET SCHEMA hub;
--rollback ALTER TABLE scope.baselines SET SCHEMA hub;
--rollback ALTER TABLE scope.scope_schema SET SCHEMA hub;
--rollback ALTER TABLE flow.requests SET SCHEMA hub;
--rollback ALTER TABLE flow.migrations SET SCHEMA hub;
--rollback ALTER TABLE flow.check_runs SET SCHEMA hub;
--rollback ALTER TABLE flow.decisions SET SCHEMA hub;
--rollback ALTER TABLE flow.releases SET SCHEMA hub;
--rollback ALTER TABLE flow.deployments SET SCHEMA hub;
--rollback ALTER TABLE lint.lint_levels SET SCHEMA hub;
--rollback ALTER TABLE lint.lint_house_rules SET SCHEMA hub;
--rollback ALTER TABLE lint.lint_rule_changes SET SCHEMA hub;
--rollback ALTER TABLE drift.drift_checks SET SCHEMA hub;
--rollback ALTER TABLE drift.drift_fixes SET SCHEMA hub;
--rollback ALTER TABLE notify.notifications SET SCHEMA hub;
--rollback ALTER TABLE notify.dba_queue_reminders SET SCHEMA hub;
--rollback ALTER TABLE notify.alert_rules SET SCHEMA hub;
--rollback ALTER TABLE notify.alert_events SET SCHEMA hub;
--rollback ALTER TABLE local.local_agents SET SCHEMA hub;
--rollback ALTER TABLE local.local_envs SET SCHEMA hub;
--rollback ALTER TABLE local.local_jobs SET SCHEMA hub;
--rollback ALTER VIEW flow.applied_migrations SET SCHEMA hub;
--rollback ALTER VIEW flow.dba_queue SET SCHEMA hub;
--rollback ALTER SEQUENCE flow.migration_version_seq SET SCHEMA hub;
--rollback ALTER SEQUENCE flow.check_run_batch_seq SET SCHEMA hub;
--rollback ALTER FUNCTION flow.check_batch_status(bigint) SET SCHEMA hub;
--rollback ALTER FUNCTION flow.release_label(bigint) SET SCHEMA hub;
--rollback ALTER FUNCTION flow.target_version(bigint) SET SCHEMA hub;
--rollback CREATE OR REPLACE FUNCTION hub.check_batch_status(p_migration_id bigint) RETURNS text
--rollback LANGUAGE sql STABLE AS $$
--rollback     SELECT CASE
--rollback         WHEN count(*) = 0 THEN NULL
--rollback         WHEN bool_and(c.status = 'queued') THEN 'queued'
--rollback         WHEN bool_or(c.status IN ('queued', 'running')) THEN 'running'
--rollback         WHEN bool_or(c.status = 'failed') THEN 'failed'
--rollback         WHEN bool_or(c.status = 'error') THEN 'error'
--rollback         ELSE 'succeeded' END
--rollback     FROM hub.check_runs c
--rollback     WHERE c.migration_id = p_migration_id
--rollback       AND c.batch = (SELECT max(batch) FROM hub.check_runs WHERE migration_id = p_migration_id)
--rollback $$;
--rollback CREATE OR REPLACE FUNCTION hub.release_label(p_release_id bigint) RETURNS text
--rollback LANGUAGE sql STABLE AS $$
--rollback     SELECT CASE WHEN r.scope = 'whitelabel' THEN 'WL' ELSE r.scope END || ' ' || r.number
--rollback     FROM hub.releases r WHERE r.id = p_release_id
--rollback $$;
--rollback CREATE OR REPLACE FUNCTION hub.target_version(p_target_database_id bigint) RETURNS text
--rollback LANGUAGE sql STABLE AS $$
--rollback     SELECT coalesce(max(r.number) FILTER (WHERE r.scope = 'whitelabel'), 0) || '.' ||
--rollback            coalesce(max(r.number) FILTER (WHERE r.scope <> 'whitelabel'), 0)
--rollback     FROM hub.applied_migrations a
--rollback     JOIN hub.migrations m ON m.id = a.migration_id
--rollback     JOIN hub.releases r ON r.id = m.release_id
--rollback     WHERE a.target_database_id = p_target_database_id
--rollback     HAVING count(*) > 0
--rollback $$;
ALTER TABLE hub.users SET SCHEMA auth;
ALTER TABLE hub.user_permission_changes SET SCHEMA auth;
ALTER TABLE hub.cargos SET SCHEMA auth;
ALTER TABLE hub.api_tokens SET SCHEMA auth;
ALTER TABLE hub.jira_accounts SET SCHEMA auth;
ALTER TABLE hub.scopes SET SCHEMA scope;
ALTER TABLE hub.target_databases SET SCHEMA scope;
ALTER TABLE hub.baselines SET SCHEMA scope;
ALTER TABLE hub.scope_schema SET SCHEMA scope;
ALTER TABLE hub.requests SET SCHEMA flow;
ALTER TABLE hub.migrations SET SCHEMA flow;
ALTER TABLE hub.check_runs SET SCHEMA flow;
ALTER TABLE hub.decisions SET SCHEMA flow;
ALTER TABLE hub.releases SET SCHEMA flow;
ALTER TABLE hub.deployments SET SCHEMA flow;
ALTER TABLE hub.lint_levels SET SCHEMA lint;
ALTER TABLE hub.lint_house_rules SET SCHEMA lint;
ALTER TABLE hub.lint_rule_changes SET SCHEMA lint;
ALTER TABLE hub.drift_checks SET SCHEMA drift;
ALTER TABLE hub.drift_fixes SET SCHEMA drift;
ALTER TABLE hub.notifications SET SCHEMA notify;
ALTER TABLE hub.dba_queue_reminders SET SCHEMA notify;
ALTER TABLE hub.alert_rules SET SCHEMA notify;
ALTER TABLE hub.alert_events SET SCHEMA notify;
ALTER TABLE hub.local_agents SET SCHEMA local;
ALTER TABLE hub.local_envs SET SCHEMA local;
ALTER TABLE hub.local_jobs SET SCHEMA local;
ALTER VIEW hub.applied_migrations SET SCHEMA flow;
ALTER VIEW hub.dba_queue SET SCHEMA flow;
ALTER SEQUENCE hub.migration_version_seq SET SCHEMA flow;
ALTER SEQUENCE hub.check_run_batch_seq SET SCHEMA flow;
ALTER FUNCTION hub.check_batch_status(bigint) SET SCHEMA flow;
ALTER FUNCTION hub.release_label(bigint) SET SCHEMA flow;
ALTER FUNCTION hub.target_version(bigint) SET SCHEMA flow;
-- O corpo das funções é texto: não acompanha a mudança de schema.
CREATE OR REPLACE FUNCTION flow.check_batch_status(p_migration_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT CASE
        WHEN count(*) = 0 THEN NULL
        WHEN bool_and(c.status = 'queued') THEN 'queued'
        WHEN bool_or(c.status IN ('queued', 'running')) THEN 'running'
        WHEN bool_or(c.status = 'failed') THEN 'failed'
        WHEN bool_or(c.status = 'error') THEN 'error'
        ELSE 'succeeded' END
    FROM flow.check_runs c
    WHERE c.migration_id = p_migration_id
      AND c.batch = (SELECT max(batch) FROM flow.check_runs WHERE migration_id = p_migration_id)
$$;
CREATE OR REPLACE FUNCTION flow.release_label(p_release_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN r.scope = 'whitelabel' THEN 'WL' ELSE r.scope END || ' ' || r.number
    FROM flow.releases r WHERE r.id = p_release_id
$$;
CREATE OR REPLACE FUNCTION flow.target_version(p_target_database_id bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT coalesce(max(r.number) FILTER (WHERE r.scope = 'whitelabel'), 0) || '.' ||
           coalesce(max(r.number) FILTER (WHERE r.scope <> 'whitelabel'), 0)
    FROM flow.applied_migrations a
    JOIN flow.migrations m ON m.id = a.migration_id
    JOIN flow.releases r ON r.id = m.release_id
    WHERE a.target_database_id = p_target_database_id
    HAVING count(*) > 0
$$;

--changeset hub:0048-comments
--comment: comentários do banco com os schemas novos
--rollback empty
COMMENT ON TABLE scope.scopes IS
    'Escopos cadastrados pelo gestor: whitelabel (vale para todos os clientes) e um por cliente. Cada um tem uma v0 fixa '
    '(scope.baselines, subida no cadastro do escopo) e os bancos dele (scope.target_databases.client).';
COMMENT ON COLUMN scope.target_databases.client IS
    'O escopo do banco (scope.scopes.name): recebe as versões do whitelabel e as dele.';
COMMENT ON COLUMN flow.check_runs.batch IS
    'A rodada: os checks da migration criados juntos, um por banco (flow.check_run_batch_seq; um check avulso é uma '
    'rodada sozinho).';
COMMENT ON COLUMN auth.users.cargo IS 'Cargo da pessoa (auth.cargos). Nulo vale como o cargo fixo do role.';
COMMENT ON TABLE notify.alert_events IS
    'Eventos do fluxo (requisição, deploy, drift, gestão), gravados na mesma transação da mudança, só quando existe regra '
    'ativa para o evento. O hub-notifier processa (processed_at) e grava as entregas em notify.notifications.';
