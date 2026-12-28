-- Dados fixos dos testes (scripts/test.sh): os testes contam com estes ids e papéis. Não editar para uso local;
-- os usuários de desenvolvimento ficam em dev_seed.sql.
BEGIN;

INSERT INTO auth.users (github_id, github_login, name, role, can_approve, can_create, can_merge,
                       can_deploy_dev, can_deploy_stg, can_deploy_prod) VALUES
    (1001, 'dev-ana', 'Ana (dev)', 'dev', false, true, false, false, false, false),
    (1002, 'dba-bia', 'Bia (dba)', 'dba', true, true, true, true, true, true)
ON CONFLICT (github_id) DO NOTHING;

INSERT INTO scope.scopes (name) VALUES ('whitelabel'), ('clientea') ON CONFLICT DO NOTHING;

INSERT INTO scope.target_databases (client, environment, wave, connection_ref) VALUES
    ('clientea', 'dev', 1, 'secret/clientea-dev'),
    ('clientea', 'prod', 2, 'secret/clientea-prod')
ON CONFLICT (client, environment) DO NOTHING;

COMMIT;
