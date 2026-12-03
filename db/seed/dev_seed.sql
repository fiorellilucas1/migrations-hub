-- Dados para desenvolvimento local: usuários do time (login no modo dev) e os bancos de destino fictícios.
-- Nunca aplicar fora de dev. O serviço hub-seed do compose aplica a cada `docker compose up`; editar este
-- arquivo e subir de novo atualiza os usuários (ON CONFLICT DO UPDATE), sem zerar o hub. Por isso, o que se muda
-- na tela Gestão para estes usuários volta ao que está aqui no próximo `up`.
-- Os testes usam outro seed: test_seed.sql.
BEGIN;

INSERT INTO hub.users (github_id, github_login, name, role, can_approve, can_create, can_merge,
                       can_deploy_dev, can_deploy_stg, can_deploy_prod, can_manage_users) VALUES
    (1001, 'dba-miguel-goncalves', 'Miguel Gonçalves', 'dba', false, true, true, true, true, true, false),
    (1002, 'dba-matheus-alves', 'Matheus Alves', 'dba', true, true, true, true, true, true, false),
    (1003, 'dba-matheus-moreira', 'Matheus Moreira', 'dba', false, true, true, true, true, true, false),
    (1004, 'dba-yuri-feital', 'Yuri Feital', 'dba', false, true, true, true, true, true, false),
    (1005, 'dba-lucas-fiorelli', 'Lucas Fiorelli', 'dba', true, true, true, true, true, true, false),
    (1006, 'dba-mariana-pacheco', 'Mariana Pacheco', 'dba', true, true, true, true, true, true, false),
    (1007, 'dba-jean-lima', 'Jean Lima', 'dba', true, true, true, true, true, true, true),
    (1008, 'dev-igor-matos', 'Igor Matos', 'dev', false, true, false, false, false, false, false)
ON CONFLICT (github_id) DO UPDATE
    SET github_login = EXCLUDED.github_login, name = EXCLUDED.name, role = EXCLUDED.role,
        can_approve = EXCLUDED.can_approve, can_create = EXCLUDED.can_create, can_merge = EXCLUDED.can_merge,
        can_deploy_dev = EXCLUDED.can_deploy_dev, can_deploy_stg = EXCLUDED.can_deploy_stg,
        can_deploy_prod = EXCLUDED.can_deploy_prod, can_manage_users = EXCLUDED.can_manage_users;

INSERT INTO hub.target_databases (client, environment, wave, connection_ref) VALUES
    ('clientea', 'dev', 1, 'secret/clientea-dev'),
    ('clientea', 'prod', 2, 'secret/clientea-prod')
ON CONFLICT (client, environment) DO NOTHING;

COMMIT;
