-- Dados fixos dos testes (scripts/test.sh): os testes contam com estes ids e papéis. Não editar para uso local;
-- os usuários de desenvolvimento ficam em dev_seed.sql.
BEGIN;

INSERT INTO hub.users (github_id, github_login, name, role, can_approve) VALUES
    (1001, 'dev-ana', 'Ana (dev)', 'dev', false),
    (1002, 'dba-bia', 'Bia (dba)', 'dba', true)
ON CONFLICT (github_id) DO NOTHING;

INSERT INTO hub.target_databases (client, environment, wave, connection_ref) VALUES
    ('clientea', 'dev', 1, 'secret/clientea-dev'),
    ('clientea', 'prod', 2, 'secret/clientea-prod')
ON CONFLICT (client, environment) DO NOTHING;

COMMIT;
