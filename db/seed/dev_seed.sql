-- Dados fictícios para desenvolvimento local. Nunca aplicar fora de dev.
--   docker compose exec -T hub-db psql -U "$HUB_DB_USER" -d "$HUB_DB_NAME" -v ON_ERROR_STOP=1 < db/seed/dev_seed.sql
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
