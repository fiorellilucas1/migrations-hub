-- Dados para desenvolvimento local: usuários do time (login no modo dev). Bancos de destino não vêm do seed: cada
-- pessoa cadastra os seus com scripts/add-target.sh.
-- Nunca aplicar fora de dev. O serviço hub-seed do compose aplica a cada `docker compose up`; editar este
-- arquivo e subir de novo atualiza os usuários (ON CONFLICT DO UPDATE), sem zerar o hub. Por isso, o que se muda
-- na tela Gestão para estes usuários volta ao que está aqui no próximo `up`.
-- Os testes usam outro seed: test_seed.sql.
BEGIN;

INSERT INTO auth.users (github_id, github_login, name, role, can_approve, can_create, can_merge,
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
        -- cargo e auto-aprovar voltam junto: com o role ou o can_approve do seed e o resto da Gestão, a linha violava
        -- fk_users_cargo ou ck_users_self_approve_needs_approve, o hub-seed falhava e a hub-api não subia
        cargo = EXCLUDED.role, can_self_approve = false,
        can_approve = EXCLUDED.can_approve, can_create = EXCLUDED.can_create, can_merge = EXCLUDED.can_merge,
        can_deploy_dev = EXCLUDED.can_deploy_dev, can_deploy_stg = EXCLUDED.can_deploy_stg,
        can_deploy_prod = EXCLUDED.can_deploy_prod, can_manage_users = EXCLUDED.can_manage_users;

COMMIT;
