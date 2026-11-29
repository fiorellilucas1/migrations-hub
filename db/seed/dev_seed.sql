-- Dados para desenvolvimento local: usuários do time (login no modo dev) e os bancos de destino fictícios.
-- Nunca aplicar fora de dev. O serviço hub-seed do compose aplica a cada `docker compose up`; editar este
-- arquivo e subir de novo atualiza os usuários (ON CONFLICT DO UPDATE), sem zerar o hub.
-- Os testes usam outro seed: test_seed.sql.
BEGIN;

INSERT INTO hub.users (github_id, github_login, name, role, can_approve) VALUES
    (1001, 'dba-miguel-goncalves', 'Miguel Gonçalves', 'dba', false),
    (1002, 'dba-matheus-alves', 'Matheus Alves', 'dba', true),
    (1003, 'dba-matheus-moreira', 'Matheus Moreira', 'dba', false),
    (1004, 'dba-yuri-feital', 'Yuri Feital', 'dba', false),
    (1005, 'dba-lucas-fiorelli', 'Lucas Fiorelli', 'dba', true),
    (1006, 'dba-mariana-pacheco', 'Mariana Pacheco', 'dba', true),
    (1007, 'dba-jean-lima', 'Jean Lima', 'dba', true),
    (1008, 'dev-igor-matos', 'Igor Matos', 'dev', false)
ON CONFLICT (github_id) DO UPDATE
    SET github_login = EXCLUDED.github_login, name = EXCLUDED.name, role = EXCLUDED.role,
        can_approve = EXCLUDED.can_approve;

INSERT INTO hub.target_databases (client, environment, wave, connection_ref) VALUES
    ('clientea', 'dev', 1, 'secret/clientea-dev'),
    ('clientea', 'prod', 2, 'secret/clientea-prod')
ON CONFLICT (client, environment) DO NOTHING;

COMMIT;
